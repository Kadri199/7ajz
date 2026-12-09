import io
import logging
import os
import subprocess
import time
import urllib.request
from urllib.parse import quote
import json
import re
import uuid
from collections import defaultdict, deque
from typing import Deque

import pytesseract
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output
from starlette.concurrency import run_in_threadpool

APP_VERSION = "0.7.0-rowwise-main"
OCRSPACE_MAX_BYTES = 950 * 1024
AZURE_API_VERSION = "2024-11-30"
AZURE_MAX_FILE_BYTES = 4 * 1024 * 1024
logger = logging.getLogger("7ajz.ocr")
MAX_FILES = 10
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_IMAGE_EDGE = 1600
MAX_IMAGE_PIXELS = 25_000_000
OCR_TIMEOUT_SECONDS = 60
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}

# Reject extremely large/decompression-bomb images before they consume the
# small memory budget available on the free service.
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

app = FastAPI(
    title="7ajz OCR API",
    version=APP_VERSION,
    description="Lightweight Arabic OCR baseline for 7ajz. Handwriting accuracy is not guaranteed."
)

allowed_origins = [
    item.strip()
    for item in os.getenv("ALLOWED_ORIGINS", "https://kadri199.github.io").split(",")
    if item.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

_requests: dict[str, Deque[float]] = defaultdict(deque)
RATE_LIMIT = 5
RATE_WINDOW_SECONDS = 60

# Tesseract is memory/CPU intensive. Run only one OCR job at a time so
# multiple uploads cannot exhaust the free instance's limited resources.
import asyncio
OCR_SEMAPHORE = asyncio.Semaphore(1)


@app.middleware("http")
async def simple_rate_limit(request: Request, call_next):
    if request.url.path == "/api/ocr" and request.method == "POST":
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = _requests[ip]
        while bucket and now - bucket[0] > RATE_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT:
            raise HTTPException(status_code=429, detail="تم تجاوز عدد المحاولات. انتظر دقيقة ثم أعد المحاولة.")
        bucket.append(now)
    return await call_next(request)


@app.get("/health")
async def health():
    # Keep this endpoint responsive even while Tesseract is processing.
    return {
        "ok": True,
        "service": "7ajz-ocr",
        "version": APP_VERSION,
        "engine": "OCR.space Engine 3 (row-by-row)" if os.getenv("OCRSPACE_API_KEY") else ("Azure Document Intelligence Layout" if os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY") else "Tesseract Arabic + English"),
        "ocrspace_configured": bool(os.getenv("OCRSPACE_API_KEY")),
        "azure_configured": bool(os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY")),
        "mode": "ocrspace-engine-3-rowwise" if os.getenv("OCRSPACE_API_KEY") else ("azure-layout" if os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY") else "lightweight-baseline"),
    }


def recognize_one_image(raw: bytes, filename: str, index: int):
    """CPU-heavy image preparation and OCR; called in a worker thread."""
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            image = image.convert("L")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError(f"تعذر فتح الصورة رقم {index} أو أن أبعادها كبيرة جدًا.")

    try:
        data = pytesseract.image_to_data(
            image,
            lang="ara+eng",
            config="--oem 1 --psm 6",
            output_type=Output.DICT,
            timeout=OCR_TIMEOUT_SECONDS,
        )
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        # pytesseract reports its configured timeout as RuntimeError;
        # it does not expose a TesseractTimeoutError exception class.
        if isinstance(exc, RuntimeError) and "timeout" not in str(exc).lower():
            raise
        raise TimeoutError(f"استغرقت قراءة الصورة رقم {index} وقتًا طويلًا. جرّب صورة أوضح أو أصغر.") from exc

    image_width, image_height = image.size
    lines_by_key = {}
    words = []
    for i, word in enumerate(data.get("text", [])):
        value = (word or "").strip()
        try:
            confidence = float(data["conf"][i])
        except (ValueError, TypeError, KeyError):
            confidence = -1
        if not value or confidence < 0:
            continue

        box = {
            "left": int(data["left"][i]),
            "top": int(data["top"][i]),
            "width": int(data["width"][i]),
            "height": int(data["height"][i]),
        }
        word_result = {
            "text": value,
            "confidence": round(confidence / 100.0, 4),
            **box,
            "block_num": int(data["block_num"][i]),
            "par_num": int(data["par_num"][i]),
            "line_num": int(data["line_num"][i]),
        }
        words.append(word_result)

        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        entry = lines_by_key.setdefault(
            key,
            {"words": [], "confidences": [], "left": [], "top": [], "right": [], "bottom": []},
        )
        entry["words"].append(value)
        entry["confidences"].append(confidence / 100.0)
        entry["left"].append(box["left"])
        entry["top"].append(box["top"])
        entry["right"].append(box["left"] + box["width"])
        entry["bottom"].append(box["top"] + box["height"])

    lines = [
        {
            "text": " ".join(entry["words"]),
            "confidence": round(sum(entry["confidences"]) / len(entry["confidences"]), 4),
            "left": min(entry["left"]),
            "top": min(entry["top"]),
            "width": max(entry["right"]) - min(entry["left"]),
            "height": max(entry["bottom"]) - min(entry["top"]),
        }
        for entry in lines_by_key.values()
        if entry["words"]
    ]
    return {
        "image": filename or f"image-{index}",
        "image_width": image_width,
        "image_height": image_height,
        "words": words,
        "lines": lines,
        "line_count": len(lines),
        "word_count": len(words),
    }


def recognize_sparse_text(raw: bytes, index: int):
    """Second OCR pass: sparse-text layout separates table cells better than page mode 6."""
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            image = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError(f"تعذر تجهيز الصورة رقم {index} للقراءة المحسنة.")

    try:
        data = pytesseract.image_to_data(
            image,
            lang="ara+eng",
            config="--oem 1 --psm 11 -c preserve_interword_spaces=1",
            output_type=Output.DICT,
            timeout=OCR_TIMEOUT_SECONDS,
        )
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, RuntimeError) and "timeout" not in str(exc).lower():
            raise
        raise TimeoutError(f"استغرقت القراءة المحسنة للصورة رقم {index} وقتًا طويلًا.") from exc

    grouped = {}
    for i, raw_text in enumerate(data.get("text", [])):
        value = (raw_text or "").strip()
        try:
            confidence = float(data["conf"][i])
        except (ValueError, TypeError, KeyError):
            confidence = -1
        if not value or confidence < 0:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        entry = grouped.setdefault(key, {"words": [], "scores": [], "left": [], "top": [], "right": [], "bottom": []})
        left, top = int(data["left"][i]), int(data["top"][i])
        width, height = int(data["width"][i]), int(data["height"][i])
        entry["words"].append(value)
        entry["scores"].append(confidence / 100.0)
        entry["left"].append(left)
        entry["top"].append(top)
        entry["right"].append(left + width)
        entry["bottom"].append(top + height)

    return [
        {
            "text": " ".join(item["words"]),
            "confidence": round(sum(item["scores"]) / len(item["scores"]), 4),
            "left": min(item["left"]),
            "top": min(item["top"]),
            "width": max(item["right"]) - min(item["left"]),
            "height": max(item["bottom"]) - min(item["top"]),
        }
        for item in grouped.values()
        if item["words"]
    ]



def _prepare_ocrspace_image(raw: bytes):
    """Compress an uploaded photo below OCR.space Free's 1 MB per-file limit."""
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            original_size = image.size
            image.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
            while True:
                for quality in (90, 86, 82, 78, 74, 70, 66):
                    output = io.BytesIO()
                    image.save(output, format="JPEG", quality=quality, optimize=True, progressive=True)
                    data = output.getvalue()
                    if len(data) <= OCRSPACE_MAX_BYTES:
                        return data, original_size, image.size
                new_size = (max(900, int(image.width * 0.88)), max(900, int(image.height * 0.88)))
                if new_size == image.size or min(image.size) <= 900:
                    raise ValueError("تعذر ضغط الصورة إلى أقل من 1 ميغابايت مع الحفاظ على وضوحها. قصّ الجدول أو التقط صورة أوضح.")
                image = image.resize(new_size, Image.Resampling.LANCZOS)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("تعذر تجهيز الصورة لخدمة OCR.space.")


def recognize_with_ocrspace(raw: bytes, filename: str, index: int):
    """OCR.space Engine 3: handwriting and table-oriented OCR; API key stays server-side."""
    key = (os.getenv("OCRSPACE_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("مفتاح OCR.space غير مضبوط. أضف OCRSPACE_API_KEY في Render Environment.")

    image_bytes, original_size, sent_size = _prepare_ocrspace_image(raw)
    def build_request(with_overlay: bool):
        boundary = "----7ajz" + uuid.uuid4().hex
        fields = {
            "OCREngine": "3",
            "language": "auto",
            "isOverlayRequired": "true" if with_overlay else "false",
            "isTable": "true",
            "scale": "true",
        }
        chunks = []
        for name, value in fields.items():
            chunks.extend([
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode(),
                b"\r\n",
            ])
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="7ajz-{index}.jpg"\r\n'.encode(),
            b"Content-Type: image/jpeg\r\n\r\n",
            image_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ])
        return urllib.request.Request(
            "https://api.ocr.space/parse/image",
            data=b"".join(chunks),
            headers={
                "apikey": key,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "7ajz/0.6.4",
            },
            method="POST",
        )

    # Try positional overlay once. If Engine 3 times out, fall back to the
    # faster text/table response instead of repeating the same expensive call.
    request = build_request(with_overlay=True)
    payload = None
    # OCR.space Engine 3 sometimes returns E563/504 after its one-minute
    # processing limit. Retry once with the same compressed image; do not
    # retry authentication, quota, or other permanent errors.
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:350]
            is_engine_timeout = exc.code == 504 and (
                "E563" in detail or "timed out" in detail.lower()
            )
            if is_engine_timeout and attempt == 0:
                request = build_request(with_overlay=False)
                continue
            if exc.code in (401, 403):
                raise ValueError("رفض OCR.space مفتاح API. تحقق من OCRSPACE_API_KEY في Render.") from exc
            if exc.code == 429:
                raise ValueError("تم بلوغ حد OCR.space المجاني مؤقتاً. حاول لاحقاً.") from exc
            if is_engine_timeout:
                raise TimeoutError("انتهت مهلة OCR.space مرتين. جرّب صورة أوضح أو أصغر.") from exc
            raise RuntimeError(f"OCR.space API error {exc.code}: {detail}") from exc
        except TimeoutError as exc:
            if attempt == 0:
                request = build_request(with_overlay=False)
                continue
            raise TimeoutError("تأخرت خدمة OCR.space حتى بعد التحويل إلى وضع القراءة الأسرع. حاول مجدداً.") from exc

    if payload is None:
        raise TimeoutError("لم تُكمل خدمة OCR.space قراءة الصورة بعد إعادة المحاولة.")

    if payload.get("IsErroredOnProcessing"):
        detail = payload.get("ErrorMessage") or payload.get("ErrorDetails") or "تعذرت قراءة الصورة."
        raise RuntimeError(f"OCR.space: {str(detail)[:300]}")
    parsed = (payload.get("ParsedResults") or [])
    if not parsed:
        raise RuntimeError("لم تُرجع خدمة OCR.space أي نتيجة للصورة.")
    page = parsed[0]
    parsed_text = page.get("ParsedText") or ""
    overlay = page.get("TextOverlay") or {}
    scale_x = original_size[0] / max(sent_size[0], 1)
    scale_y = original_size[1] / max(sent_size[1], 1)

    def scaled_box(left, top, width, height):
        return {
            "left": round(float(left or 0) * scale_x),
            "top": round(float(top or 0) * scale_y),
            "width": round(float(width or 0) * scale_x),
            "height": round(float(height or 0) * scale_y),
        }

    lines, words = [], []
    for line in overlay.get("Lines", []):
        line_words = []
        for word in line.get("Words", []):
            value = (word.get("WordText") or "").strip()
            if not value:
                continue
            box = scaled_box(word.get("Left"), word.get("Top"), word.get("Width"), word.get("Height"))
            words.append({"text": value, "confidence": None, **box})
            line_words.append({"text": value, **box})
        if line_words:
            # OCR.space may return Arabic words in visual left-to-right order.
            # Rebuild the line in Arabic reading order using their x positions.
            line_words.sort(key=lambda item: item["left"], reverse=True)
            box = scaled_box(
                min((w.get("Left", 0) for w in line.get("Words", [])), default=0),
                line.get("MinTop", 0),
                max((w.get("Left", 0) + w.get("Width", 0) for w in line.get("Words", [])), default=0)
                  - min((w.get("Left", 0) for w in line.get("Words", [])), default=0),
                line.get("MaxHeight", 0),
            )
            lines.append({"text": " ".join(item["text"] for item in line_words), "confidence": None, **box})

    if not lines:
        lines = [
            {"text": item.strip(), "confidence": None, "left": 0, "top": 0, "width": 0, "height": 0}
            for item in parsed_text.splitlines() if item.strip()
        ]

    # Engine 3 returns detected tables as Markdown. Convert those rows to the
    # same cell-map shape used by the 7ajz review screen.
    table_rows = []
    for raw_line in parsed_text.splitlines():
        line = raw_line.strip()
        if "|" not in line:
            continue
        parts = [part.strip() for part in line.strip("|").split("|")]
        if len(parts) < 2:
            continue
        if all(re.fullmatch(r":?-{2,}:?", part.replace(" ", "")) for part in parts):
            continue
        table_rows.append(parts)
    col_count = max((len(row) for row in table_rows), default=0)
    cell_rows = []
    for ri, row in enumerate(table_rows):
        cell_rows.append({
            "row_index": ri,
            "cells": [
                {"column_index": ci, "text": row[ci] if ci < len(row) else "",
                 "confidence": None, "parts": []}
                for ci in range(col_count)
            ],
        })
    # Prefer true word coordinates when OCR.space supplies them. If the
    # provider returns a Markdown table but no word boxes (overlay timeout or
    # unavailable geometry), use its explicit row/column structure for preview
    # only. This is not a claim that the values were spatially located.
    try:
        grid = inspect_grid(raw)
        grid["width"] = original_size[0]
        grid["height"] = original_size[1]
        headers = table_rows[0] if table_rows else []
        cell_map = map_sparse_text_to_cells(
            words, grid,
            expected_column_count=len(headers) if headers else None,
            column_headers=headers,
        )
        if not words:
            cell_map = {
                "rows": [], "row_count": 0, "column_count": len(headers),
                "error": "خدمة OCR لم تُرجع إحداثيات للكلمات. النص المقروء لا يكفي لتحديد خلية العلامة؛ لم نوزع أي علامة.",
                "position_method": "coordinates-required",
            }
    except Exception:
        logger.exception("Cell mapping failed for image %s", index)
        grid = {
            "width": original_size[0], "height": original_size[1],
            "horizontal_lines": [], "vertical_lines": [],
            "error": "تعذر تحديد حدود الجدول آلياً",
        }
        cell_map = {
            "rows": [], "row_count": 0, "column_count": col_count,
            "error": "تعذر تحديد شبكة الخلايا مكانياً. لم نستخدم ترتيب النص بديلاً عن مواضع الخلايا.",
            "position_method": "coordinates-required",
        }
    return {
        "image": filename or f"image-{index}",
        "image_width": original_size[0],
        "image_height": original_size[1],
        "words": words,
        "lines": lines,
        "sparse_lines": lines,
        "line_count": len(lines),
        "word_count": len(words),
        "parsed_text": parsed_text,
        "grid": grid,
        "cell_map": cell_map,
        "engine": "OCR.space Engine 3",
        "ocrspace_status": "succeeded",
        "compressed_bytes": len(image_bytes),
    }


def _azure_request(url: str, key: str, body: bytes | None = None):
    headers = {"Ocp-Apim-Subscription-Key": key}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/octet-stream"
        data = body
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            payload = response.read()
            return response.status, response.headers, json.loads(payload.decode("utf-8")) if payload else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        if exc.code in (401, 403):
            raise ValueError("رفض Azure المفتاح أو الصلاحية. تحقق من AZURE_DI_KEY والمنطقة.") from exc
        if exc.code == 404:
            raise ValueError("لم يتم العثور على Azure endpoint. تحقق من AZURE_DI_ENDPOINT.") from exc
        if exc.code == 429:
            raise ValueError("تجاوزت حد طلبات Azure المجانية مؤقتاً. حاول لاحقاً.") from exc
        raise ValueError(f"Azure API error {exc.code}: {detail}") from exc


def recognize_with_azure_layout(raw: bytes, filename: str, index: int):
    """Use Azure Document Intelligence prebuilt-layout; key stays server-side."""
    endpoint = (os.getenv("AZURE_DI_ENDPOINT") or "").strip().rstrip("/")
    key = (os.getenv("AZURE_DI_KEY") or "").strip()
    if not endpoint or not key:
        raise RuntimeError("Azure غير مهيأ بعد. أضف AZURE_DI_ENDPOINT وAZURE_DI_KEY في Render Environment.")
    if len(raw) > AZURE_MAX_FILE_BYTES:
        raise ValueError(f"الصورة {index} أكبر من 4 MB؛ هذا حد Azure F0 المجاني.")
    url = (
        f"{endpoint}/documentintelligence/documentModels/prebuilt-layout:analyze"
        f"?api-version={AZURE_API_VERSION}"
    )
    _, headers, _ = _azure_request(url, key, raw)
    operation_url = headers.get("Operation-Location") or headers.get("operation-location")
    if not operation_url:
        raise RuntimeError("لم يُرجع Azure رابط متابعة التحليل.")
    result_payload = None
    for _ in range(55):
        time.sleep(1)
        _, _, payload = _azure_request(operation_url, key)
        status = payload.get("status", "").lower()
        if status == "succeeded":
            result_payload = payload.get("analyzeResult") or {}
            break
        if status == "failed":
            message = (payload.get("error") or {}).get("message", "فشل تحليل Azure.")
            raise RuntimeError(message[:400])
    if result_payload is None:
        raise TimeoutError(f"تأخر Azure في تحليل الصورة رقم {index}. حاول مجدداً.")

    pages = result_payload.get("pages") or []
    page = pages[0] if pages else {}
    page_width = float(page.get("width") or 1)
    page_height = float(page.get("height") or 1)
    unit = page.get("unit", "pixel")
    scale_x = 1.0 if unit == "pixel" else 1.0
    scale_y = 1.0 if unit == "pixel" else 1.0

    def polygon_box(polygon):
        if not polygon:
            return {"left": 0, "top": 0, "width": 0, "height": 0}
        if polygon and isinstance(polygon[0], dict):
            points = [(float(p.get("x", 0)), float(p.get("y", 0))) for p in polygon]
        else:
            points = list(zip(polygon[0::2], polygon[1::2]))
        xs = [float(p[0]) for p in points]
        ys = [float(p[1]) for p in points]
        return {
            "left": round(min(xs) * scale_x),
            "top": round(min(ys) * scale_y),
            "width": round((max(xs) - min(xs)) * scale_x),
            "height": round((max(ys) - min(ys)) * scale_y),
        }

    lines = []
    words = []
    for p in pages:
        for line in p.get("lines", []):
            region = (line.get("boundingPolygon") or [])
            lines.append({
                "text": line.get("content", ""),
                "confidence": None,
                **polygon_box(region),
            })
        for word in p.get("words", []):
            words.append({
                "text": word.get("content", ""),
                "confidence": word.get("confidence"),
                **polygon_box(word.get("boundingPolygon") or []),
            })

    tables = []
    for table in result_payload.get("tables", []):
        row_count = int(table.get("rowCount", 0))
        col_count = int(table.get("columnCount", 0))
        cells = [[{"text": "", "confidence": 0, "parts": []} for _ in range(col_count)] for _ in range(row_count)]
        for cell in table.get("cells", []):
            ri, ci = int(cell.get("rowIndex", 0)), int(cell.get("columnIndex", 0))
            if 0 <= ri < row_count and 0 <= ci < col_count:
                region = (cell.get("boundingRegions") or [{}])[0]
                box = polygon_box(region.get("polygon") or [])
                cells[ri][ci] = {
                    "text": cell.get("content", ""),
                    "confidence": 0,
                    "parts": [],
                    **box,
                }
        tables.append({
            "row_count": row_count,
            "column_count": col_count,
            "rows": [
                {"row_index": ri, "cells": [
                    {"column_index": ci, **cell}
                    for ci, cell in enumerate(row)
                ]}
                for ri, row in enumerate(cells)
            ],
        })

    return {
        "image": filename or f"image-{index}",
        "image_width": round(page_width),
        "image_height": round(page_height),
        "words": words,
        "lines": lines,
        "sparse_lines": lines,
        "line_count": len(lines),
        "word_count": len(words),
        "azure_tables": tables,
        "cell_map": tables[0] if tables else {
            "rows": [], "row_count": 0, "column_count": 0,
            "error": "لم يعثر Azure على جدول واضح في الصورة."
        },
        "engine": "Azure Document Intelligence prebuilt-layout",
        "azure_status": "succeeded",
    }


# Fixed, public test fixtures in this repository. No arbitrary URL is accepted,
# which avoids turning this diagnostic endpoint into an SSRF proxy.
TEST_IMAGES = [
    {
        "name": "test image 1.jpg",
        "url": "https://raw.githubusercontent.com/Kadri199/7ajz/main/test%20image%201.jpg",
    },
    {
        "name": "test image 2.jpg",
        "url": "https://raw.githubusercontent.com/Kadri199/7ajz/main/test%20image%202.jpg",
    },
]


def infer_table_rows(horizontal_lines):
    """Find a uniform run of printed table rules while ignoring text baselines.

    A short dark text stroke can be detected as a horizontal rule.  Do not let
    such an off-pitch candidate become the new anchor: doing so can hide the
    real top border and silently remove the first pupil row from the grid.
    """
    values = sorted(set(float(v) for v in horizontal_lines))
    if len(values) < 4:
        return values
    gaps = sorted(
        b - a for a, b in zip(values, values[1:])
        if 0.025 <= b - a <= 0.09
    )
    if not gaps:
        return values
    step = gaps[len(gaps) // 2]
    tolerance = max(0.004, step * 0.18)
    best = []
    for start in range(len(values)):
        chain = [values[start]]
        for value in values[start + 1:]:
            gap = value - chain[-1]
            if abs(gap - step) <= tolerance:
                chain.append(value)
            elif gap > step * 1.65:
                # A missing printed rule breaks this candidate run.  Try
                # another start rather than inventing a boundary.
                break
            # Ignore short text strokes and off-pitch detections without
            # advancing the anchor; the next real rule is measured from the
            # last accepted table boundary.
        if len(chain) > len(best):
            best = chain
    return best if len(best) >= 4 else values


def _merge_nearby_grid_lines(values, min_distance=0.008):
    """Collapse duplicate detections of the same printed rule."""
    ordered = sorted(set(float(v) for v in values))
    groups = []
    for value in ordered:
        if not groups or value - groups[-1][-1] > min_distance:
            groups.append([value])
        else:
            groups[-1].append(value)
    return [sum(group) / len(group) for group in groups]


def map_sparse_text_to_cells(sparse_lines, grid, expected_column_count=None, column_headers=None):
    """Map OCR word boxes to cells only when the detected geometry is plausible."""
    ys = _merge_nearby_grid_lines(infer_table_rows(grid.get("horizontal_lines", [])), 0.006)
    xs = _merge_nearby_grid_lines(grid.get("vertical_lines", []), 0.008)
    if len(xs) < 2 or len(ys) < 2:
        return {"rows": [], "row_count": 0, "column_count": 0,
                "error": "لم نتمكن من تحديد حدود الصفوف والأعمدة بثقة؛ لم نوزع أي علامة."}
    row_count, col_count = len(ys) - 1, len(xs) - 1
    if expected_column_count and col_count != expected_column_count:
        return {"rows": [], "row_count": row_count, "column_count": col_count,
                "expected_column_count": expected_column_count,
                "error": f"عدد الأعمدة المكتشفة ({col_count}) لا يطابق أعمدة عنوان الجدول ({expected_column_count}). أوقفنا التوزيع لتجنب نقل علامة إلى عمود خاطئ."}
    width = max(float(grid.get("width", 1)), 1)
    height = max(float(grid.get("height", 1)), 1)
    cells = [[[] for _ in range(col_count)] for _ in range(row_count)]
    for item in sparse_lines:
        left, top = float(item.get("left", 0)), float(item.get("top", 0))
        box_width, box_height = float(item.get("width", 0)), float(item.get("height", 0))
        cx, cy = (left + box_width / 2) / width, (top + box_height / 2) / height
        row = next((i for i in range(row_count) if ys[i] <= cy <= ys[i + 1]), None)
        col = next((i for i in range(col_count) if xs[i] <= cx <= xs[i + 1]), None)
        if row is not None and col is not None:
            cells[row][col].append({
                "text": item.get("text", ""),
                "confidence": item.get("confidence"),
                "box": {"left": left, "top": top, "width": box_width, "height": box_height},
            })
    rows = []
    for ri, row_cells in enumerate(cells):
        rows.append({
            "row_index": ri, "top": ys[ri], "bottom": ys[ri + 1],
            "cells": [{
                "column_index": ci, "left": xs[ci], "right": xs[ci + 1],
                "header": (column_headers or [])[ci] if ci < len(column_headers or []) else None,
                "text": " ".join(part["text"] for part in sorted(
                    parts, key=lambda part: (part["box"]["top"], -part["box"]["left"]))),
                "confidence": round(sum((part["confidence"] or 0) for part in parts) / len(parts), 3) if parts else None,
                "parts": sorted(parts, key=lambda part: (part["box"]["top"], -part["box"]["left"])),
            } for ci, parts in enumerate(row_cells)],
        })
    return {"rows": rows, "row_count": row_count, "column_count": col_count,
            "source": "OCR word coordinates + verified grid",
            "position_method": "row-and-cell-geometry",
            "reading_direction": "rtl"}


def inspect_grid(raw: bytes):
    """Estimate table rules from dark-pixel projections; this is diagnostic only."""
    with Image.open(io.BytesIO(raw)) as opened:
        image = ImageOps.exif_transpose(opened).convert("L")
        image.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        width, height = image.size
        pixels = image.load()

        row_scores = []
        for y in range(height):
            dark = sum(1 for x in range(width) if pixels[x, y] < 105)
            row_scores.append(dark / max(width, 1))
        col_scores = []
        for x in range(width):
            dark = sum(1 for y in range(height) if pixels[x, y] < 105)
            col_scores.append(dark / max(height, 1))

        def group_lines(scores, threshold, min_gap=2):
            selected = [i for i, score in enumerate(scores) if score >= threshold]
            groups = []
            for pos in selected:
                if not groups or pos - groups[-1][-1] > min_gap:
                    groups.append([pos])
                else:
                    groups[-1].append(pos)
            return [
                round((sum(group) / len(group)) / max(len(scores) - 1, 1), 5)
                for group in groups
                if len(group) >= 1
            ]

        # Full-width/full-height rules score strongly; text fragments are
        # usually below these thresholds. The overlay helps us tune thresholds.
        return {
            "width": width,
            "height": height,
            "horizontal_lines": group_lines(row_scores, 0.34, 2),
            "vertical_lines": group_lines(col_scores, 0.30, 2),
        }


@app.get("/api/diagnose-tests")
async def diagnose_test_images():
    reports = []
    for item in TEST_IMAGES:
        try:
            request = urllib.request.Request(
                item["url"],
                headers={"User-Agent": "7ajz-diagnostic/1.0"},
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read(6 * 1024 * 1024 + 1)
            if len(raw) > 6 * 1024 * 1024:
                raise ValueError("الصورة أكبر من الحد المسموح.")
            grid = await run_in_threadpool(inspect_grid, raw)
            reports.append({"name": item["name"], "image_url": item["url"], **grid})
        except Exception as exc:
            logger.exception("Could not diagnose fixture %s", item["name"])
            reports.append({
                "name": item["name"],
                "error": f"{type(exc).__name__}: {str(exc)[:160]}",
            })
    return {"ok": True, "version": APP_VERSION, "results": reports}


def recognize_with_ocrspace_rowwise(raw: bytes, filename: str, index: int):
    """Use one OCR.space request per sheet, then map returned word boxes to cells."""
    grid = inspect_grid(raw)
    horizontal = _merge_nearby_grid_lines(infer_table_rows(grid.get("horizontal_lines", [])), 0.006)
    vertical = _merge_nearby_grid_lines(grid.get("vertical_lines", []), 0.008)
    row_count, col_count = len(horizontal) - 1, len(vertical) - 1
    if row_count < 2 or row_count > 60:
        raise ValueError(f"تعذر تحديد صفوف الجدول بثقة (عدد الحدود: {len(horizontal)}). لم نوزع أي علامة.")
    if col_count < 2 or col_count > 20:
        raise ValueError(f"تعذر تحديد أعمدة الجدول بثقة (عدد الأعمدة: {col_count}). لم نوزع أي علامة.")

    # Previously the backend sent a separate OCR request for every row.
    # A full-sheet request prevents free-tier request/rate quota exhaustion.
    result = recognize_with_ocrspace(raw, filename or f"image-{index}", index)
    words, lines = result.get("words") or [], result.get("lines") or []
    with Image.open(io.BytesIO(raw)) as opened:
        image = ImageOps.exif_transpose(opened)
        image.load()
        width, height = image.size

    matrix = [[[] for _ in range(col_count)] for _ in range(row_count)]
    unmapped = 0
    for word in words:
        cx = (float(word.get("left", 0)) + float(word.get("width", 0)) / 2) / max(width, 1)
        cy = (float(word.get("top", 0)) + float(word.get("height", 0)) / 2) / max(height, 1)
        ri = next((r for r in range(row_count) if horizontal[r] <= cy <= horizontal[r + 1]), None)
        ci = next((c for c in range(col_count) if vertical[c] <= cx <= vertical[c + 1]), None)
        if ri is None or ci is None:
            unmapped += 1
        else:
            matrix[ri][ci].append(word)

    # OCR.space's ParsedText often contains a complete Markdown table even
    # when TextOverlay has no word boxes. In that case the geometry map above
    # is blank (the UI displays dashes) despite the OCR text containing marks.
    # Fall back to the provider's explicit table rows, preserving their order.
    fallback_cell_map = None
    fallback_row_reports = None
    if not words or not any(parts for row in matrix for parts in row):
        markdown_rows = []
        for raw_line in str(result.get("parsed_text") or "").splitlines():
            line = raw_line.strip()
            if "|" not in line:
                continue
            parts = [part.strip() for part in line.strip("|").split("|")]
            if len(parts) < 2:
                continue
            if all(re.fullmatch(r":?-{2,}:?", part.replace(" ", "")) for part in parts):
                continue
            markdown_rows.append(parts)
        if markdown_rows:
            table_col_count = max(len(row) for row in markdown_rows)
            table_rows = []
            for ri, values in enumerate(markdown_rows):
                cells = [{"column_index": ci, "left": ci / table_col_count,
                          "right": (ci + 1) / table_col_count,
                          "text": values[ci] if ci < len(values) else "",
                          "confidence": None, "parts": []}
                         for ci in range(table_col_count)]
                table_rows.append({"row_index": ri, "cells": cells,
                                   "status": "succeeded" if any(c["text"] for c in cells) else "needs_review"})
            fallback_cell_map = {
                "rows": table_rows, "row_count": len(table_rows),
                "column_count": table_col_count,
                "source": "OCR.space ParsedText Markdown table fallback (row/column order)",
                "position_method": "provider-table-structure-fallback",
                "reading_direction": "rtl",
                "error": "اعتمدنا ترتيب جدول OCR المستخرج لأن إحداثيات الكلمات غير متاحة؛ راجع العلامات قبل التصدير.",
            }
            fallback_row_reports = [{"row_index": ri, "status": row["status"],
                                     "word_count": sum(bool(c["text"]) for c in row["cells"]),
                                     "error": None if row["status"] == "succeeded" else "صف فارغ"}
                                    for ri, row in enumerate(table_rows)]

    rows, reports = [], []
    for ri, row in enumerate(matrix):
        cells, count = [], 0
        for ci, parts in enumerate(row):
            parts.sort(key=lambda p: (float(p.get("top", 0)), -float(p.get("left", 0))))
            count += len(parts)
            cells.append({
                "column_index": ci, "left": vertical[ci], "right": vertical[ci + 1],
                "text": " ".join(str(p.get("text", "")).strip() for p in parts if str(p.get("text", "")).strip()),
                "confidence": None, "parts": parts,
            })
        status = "succeeded" if count else "needs_review"
        reports.append({"row_index": ri, "status": status, "word_count": count,
                        "error": None if count else "لم تُحدد كلمات داخل هذا الصف؛ راجع العلامات يدوياً."})
        rows.append({"row_index": ri, "top": horizontal[ri], "bottom": horizontal[ri + 1],
                     "cells": cells, "status": status})

    result.update({
        "image_width": width, "image_height": height, "sparse_lines": lines,
        "grid": {**grid, "horizontal_lines": horizontal, "vertical_lines": vertical,
                 "width": width, "height": height},
        "cell_map": (fallback_cell_map if fallback_cell_map is not None else
                      {"rows": rows, "row_count": row_count, "column_count": col_count,
                       "source": "single full-sheet OCR request + original grid geometry",
                       "position_method": "full-sheet-word-coordinates-and-cell-geometry",
                       "reading_direction": "rtl", "row_reports": reports,
                       "unmapped_word_count": unmapped,
                       "error": "قراءة بطلب OCR واحد وربط هندسي بالخلايا؛ لا يتم تخمين العلامات."}),
        "rowwise": False,
        "row_count": (fallback_cell_map["row_count"] if fallback_cell_map is not None else row_count),
        "row_reports": (fallback_row_reports if fallback_row_reports is not None else reports),
        "engine": "OCR.space Engine 3 (full-sheet spatial mapping)",
        "ocrspace_status": "succeeded" if words else "needs_review",
    })
    return result



def recognize_with_ocrspace_or_local(raw: bytes, filename: str, index: int):
    """Prefer OCR.space, but fall back to the installed local Arabic Tesseract OCR on quota/network failures."""
    try:
        return recognize_with_ocrspace_rowwise(raw, filename, index)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {str(exc)[:180]}"
        logger.warning("OCR.space unavailable for %s; using local Tesseract fallback: %s", filename, reason)
        try:
            local = recognize_one_image(raw, filename, index)
            sparse = recognize_sparse_text(raw, index)
            grid = inspect_grid(raw)
            grid["width"] = local["image_width"]
            grid["height"] = local["image_height"]
            # Use word-level boxes first; sparse-line boxes are a second chance
            # when the normal page segmentation did not locate any text.
            cell_map = map_sparse_text_to_cells(local.get("words", []), grid)
            if not cell_map.get("rows"):
                cell_map = map_sparse_text_to_cells(sparse, grid)
            row_reports = [
                {
                    "row_index": row.get("row_index", ri),
                    "status": "succeeded" if any((cell.get("text") or "").strip() for cell in row.get("cells", [])) else "needs_review",
                    "word_count": sum(bool((cell.get("text") or "").strip()) for cell in row.get("cells", [])),
                    "error": None if any((cell.get("text") or "").strip() for cell in row.get("cells", [])) else "لم تُقرأ كلمات في هذا الصف؛ راجع العلامات يدوياً.",
                }
                for ri, row in enumerate(cell_map.get("rows", []))
            ]
            cell_map["row_reports"] = row_reports
            cell_map["error"] = (cell_map.get("error") or "") + " — استُخدمت قراءة محلية بديلة بعد تعذر OCR.space."
            local.update({
                "sparse_lines": sparse,
                "grid": grid,
                "cell_map": cell_map,
                "rowwise": False,
                "row_count": cell_map.get("row_count", 0),
                "row_reports": row_reports,
                "engine": "Tesseract Arabic + English (local fallback)",
                "ocrspace_status": "local-fallback",
                "fallback_reason": reason,
            })
            return local
        except Exception as fallback_exc:
            logger.exception("Local OCR fallback also failed for image %s", index)
            raise RuntimeError(
                "تعذرت قراءة الصورة عبر OCR.space والقراءة المحلية. "
                f"OCR.space: {reason}. القراءة المحلية: {type(fallback_exc).__name__}: {str(fallback_exc)[:140]}"
            ) from fallback_exc


def _norm_student_name(value: str) -> str:
    import unicodedata
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", value)
    value = re.sub(r"[أإآٱ]", "ا", value).replace("ى", "ي").replace("ة", "ه")
    value = re.sub(r"[ؤئ]", "ء", value)
    return " ".join(re.findall(r"[\w]+", value.lower(), flags=re.UNICODE))


@app.post("/api/fill-workbook")
async def fill_workbook(
    workbook: UploadFile = File(...),
    updates: str = Form(...),
    overwrite: str = Form("false"),
):
    """Write reviewed marks into a copy of the workbook by fixed worksheet row, not OCR name matching."""
    try:
        from openpyxl import load_workbook
        payload = json.loads(updates)
        if not isinstance(payload, list) or not payload or len(payload) > 1000:
            raise ValueError("قائمة التحديثات فارغة أو غير صالحة.")
        raw = await workbook.read(10 * 1024 * 1024 + 1)
        if len(raw) > 10 * 1024 * 1024:
            raise ValueError("ملف Excel أكبر من 10 ميغابايت.")
        wb = load_workbook(io.BytesIO(raw))
        allow_overwrite = str(overwrite).lower() == "true"
        for item in payload:
            subject = str(item.get("subject", "")).strip()
            marks = item.get("marks")
            row_number = item.get("row_number")
            if subject not in wb.sheetnames:
                raise ValueError(f"لم يتم العثور على صفحة المادة: {subject}")
            if not isinstance(marks, list) or not marks:
                raise ValueError("قائمة العلامات غير مكتملة.")
            ws = wb[subject]
            try:
                row = int(row_number)
            except (TypeError, ValueError):
                raise ValueError("رقم صف Excel غير صالح.")
            if row < 9 or row > ws.max_row:
                raise ValueError(f"الصف {row} خارج نطاق التلاميذ في صفحة {subject}.")
            # Row identity comes from its fixed position in the photographed list.
            # Names are only checked for a non-empty pupil row; they are never OCR-matched.
            if ws.cell(row, 2).value in (None, "") or ws.cell(row, 3).value in (None, ""):
                raise ValueError(f"الصف {row} في صفحة {subject} لا يحتوي على تلميذ؛ أوقفنا الإدراج لتجنب إزاحة العلامات.")
            mark_cols = []
            total_col = None
            for col in range(5, ws.max_column + 1):
                heading = str(ws.cell(8, col).value or "").strip()
                normalized_heading = re.sub(r"\\s+", " ", heading).lower()
                code = ws.cell(7, col).value
                if "ملاحظ" in normalized_heading or "obs" in normalized_heading:
                    continue
                if re.search(r"المجموع(?:\\s*(?:العام|الكلي|النهائي))?|\\btotal\\b|\\bsum\\b", normalized_heading):
                    total_col = col
                    continue
                if "/10" in normalized_heading or "/20" in normalized_heading or (code is not None and str(code).isdigit()):
                    mark_cols.append(col)
            if len(mark_cols) != len(marks):
                raise ValueError(f"عدد العلامات لا يطابق أعمدة صفحة {subject} في الصف {row}.")
            for col, mark in zip(mark_cols, marks):
                if mark is None or str(mark).strip() == "":
                    continue
                try:
                    number = float(mark)
                except (TypeError, ValueError):
                    raise ValueError("توجد علامة غير رقمية.")
                if not 0 <= number <= 20:
                    raise ValueError("يجب أن تكون العلامات بين 0 و20.")
                current = ws.cell(row, col).value
                if current not in (None, "") and not allow_overwrite:
                    raise ValueError(f"توجد علامة سابقة في صفحة {subject}، الصف {row}. فعّل خيار الاستبدال بعد المراجعة.")
                ws.cell(row, col).value = number
            total_value = item.get("total")
            if total_value is not None and str(total_value).strip() != "":
                if total_col is None:
                    raise ValueError(f"لم يتم العثور على عمود المجموع في صفحة {subject}.")
                try:
                    total_number = float(total_value)
                except (TypeError, ValueError):
                    raise ValueError("قيمة المجموع ليست رقماً صالحاً.")
                if not 0 <= total_number <= 9999:
                    raise ValueError("قيمة المجموع خارج النطاق المسموح.")
                current_total = ws.cell(row, total_col).value
                if current_total not in (None, "") and not allow_overwrite:
                    raise ValueError(f"توجد قيمة مجموع سابقة في صفحة {subject}، الصف {row}. فعّل خيار الاستبدال بعد المراجعة.")
                ws.cell(row, total_col).value = total_number
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        from fastapi.responses import StreamingResponse
        filename = (workbook.filename or "7ajz-filled.xlsx").rsplit(".", 1)[0] + "_7ajz-filled.xlsx"
        # HTTP headers are Latin-1 by default; use an ASCII fallback plus
        # RFC 5987 UTF-8 encoding so Arabic workbook names download safely.
        encoded_filename = quote(filename, safe="")
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="7ajz-filled.xlsx"; '
                    f"filename*=UTF-8''{encoded_filename}"
                )
            }
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Workbook fill failed")
        raise HTTPException(status_code=400, detail=f"تعذر معالجة ملف Excel: {str(exc)[:180]}")
    finally:
        await workbook.close()


@app.post("/api/ocr")
async def recognize_images(files: list[UploadFile] = File(...), subjects: list[str] = Form(...)):
    if not files:
        raise HTTPException(status_code=400, detail="لم يتم إرسال أي صورة.")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى هو {MAX_FILES} صور.")
    if len(subjects) != len(files) or any(not subject.strip() for subject in subjects):
        raise HTTPException(status_code=400, detail="يجب تحديد مادة مستقلة لكل صورة.")

    results = []
    total_bytes = 0

    async with OCR_SEMAPHORE:
        for index, upload in enumerate(files, start=1):
            if upload.content_type not in ALLOWED_TYPES:
                raise HTTPException(status_code=415, detail=f"الصورة {index}: الصيغة غير مدعومة.")

            raw = await upload.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail=f"الصورة {index} تتجاوز 5 ميغابايت.")
            if os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY") and len(raw) > AZURE_MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail=f"الصورة {index} تتجاوز 4 MB، وهو حد Azure F0 المجاني.")
            total_bytes += len(raw)
            if total_bytes > MAX_TOTAL_BYTES:
                raise HTTPException(status_code=413, detail="الحجم الإجمالي للصور يتجاوز 20 ميغابايت.")

            try:
                if os.getenv("OCRSPACE_API_KEY"):
                    result = await run_in_threadpool(
                        recognize_with_ocrspace_or_local, raw, upload.filename or f"image-{index}", index
                    )
                elif os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY"):
                    result = await run_in_threadpool(
                        recognize_with_azure_layout, raw, upload.filename or f"image-{index}", index
                    )
                else:
                    result = await run_in_threadpool(
                        recognize_one_image, raw, upload.filename or f"image-{index}", index
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            except TimeoutError as exc:
                raise HTTPException(status_code=504, detail=str(exc))
            except Exception as exc:
                logger.exception("OCR failed for image %s (%s)", index, upload.filename or "unnamed")
                raise HTTPException(
                    status_code=500,
                    detail=f"حدث خطأ أثناء قراءة الصورة رقم {index} ({type(exc).__name__}: {str(exc)[:180]}).",
                )
            finally:
                await upload.close()

            # Azure already returns layout-aware lines, tables and cells. Keep the
            # Tesseract sparse/grid passes only for the fallback engine.
            if result.get("engine", "").startswith(("Azure", "OCR.space")):
                result["subject"] = subjects[index - 1].strip()
                results.append(result)
                del raw
                await upload.close()
                continue
            try:
                result["sparse_lines"] = await run_in_threadpool(recognize_sparse_text, raw, index)
            except Exception:
                logger.exception("Sparse OCR failed for image %s", index)
                result["sparse_lines"] = []

            # Detect the table grid separately from OCR text. Normalized line
            # positions let the browser draw the detected rows/columns over the
            # original photo without relying on OCR word recognition.
            try:
                result["grid"] = await run_in_threadpool(inspect_grid, raw)
            except Exception:
                logger.exception("Grid detection failed for image %s", index)
                result["grid"] = {
                    "width": result["image_width"],
                    "height": result["image_height"],
                    "horizontal_lines": [],
                    "vertical_lines": [],
                    "error": "تعذر تحديد خطوط الجدول آلياً",
                }
            result["grid"]["width"] = result["image_width"]
            result["grid"]["height"] = result["image_height"]
            # Group sparse OCR detections into estimated table cells for review.
            # This is spatial grouping only; it does not certify a mark or student.
            try:
                result["cell_map"] = await run_in_threadpool(
                    map_sparse_text_to_cells, result.get("sparse_lines", []), result["grid"]
                )
            except Exception:
                logger.exception("Cell mapping failed for image %s", index)
                result["cell_map"] = {"rows": [], "row_count": 0, "column_count": 0, "error": "تعذر ربط النصوص بالخلايا."}
            result["subject"] = subjects[index - 1].strip()
            results.append(result)
            del raw

    return {
        "ok": True,
        "engine": "OCR.space Engine 3" if os.getenv("OCRSPACE_API_KEY") else ("Azure Document Intelligence prebuilt-layout" if os.getenv("AZURE_DI_ENDPOINT") and os.getenv("AZURE_DI_KEY") else "Tesseract Arabic + English"),
        "results": results,
        "notice": "قد يخطئ OCR في قراءة الخط اليدوي أو النقاط. راجع كل خلية يدوياً قبل اعتماد أي علامة.",
    }
