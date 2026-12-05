import io
import logging
import os
import subprocess
import time
import urllib.request
from collections import defaultdict, deque
from typing import Deque

import pytesseract
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output
from starlette.concurrency import run_in_threadpool

APP_VERSION = "0.4.0"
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
        "engine": "Tesseract Arabic + English",
        "mode": "lightweight-baseline",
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
    """Keep the longest near-uniform run of row rules, excluding title/text rules."""
    values = sorted(set(float(v) for v in horizontal_lines))
    if len(values) < 4:
        return values
    gaps = sorted(b - a for a, b in zip(values, values[1:]) if 0.025 <= b - a <= 0.09)
    if not gaps:
        return values
    step = gaps[len(gaps) // 2]
    best = []
    for start in range(len(values)):
        chain = [values[start]]
        for value in values[start + 1:]:
            gap = value - chain[-1]
            if 0.025 <= gap <= 0.09 and abs(gap - step) <= max(0.008, step * 0.22):
                chain.append(value)
            elif gap > step * 1.65:
                break
        if len(chain) > len(best):
            best = chain
    return best if len(best) >= 4 else values


def map_sparse_text_to_cells(sparse_lines, grid):
    """Assign OCR text regions to geometric table cells by their centers."""
    ys = infer_table_rows(grid.get("horizontal_lines", []))
    xs = sorted(set(float(v) for v in grid.get("vertical_lines", [])))
    if len(xs) < 2 or len(ys) < 2:
        return {"rows": [], "row_count": 0, "column_count": 0, "error": "لم يتم تحديد شبكة خلايا كافية."}
    row_count, col_count = len(ys) - 1, len(xs) - 1
    cells = [[[] for _ in range(col_count)] for _ in range(row_count)]
    for item in sparse_lines:
        cx = (float(item.get("left", 0)) + float(item.get("width", 0)) / 2) / max(grid.get("width", 1), 1)
        cy = (float(item.get("top", 0)) + float(item.get("height", 0)) / 2) / max(grid.get("height", 1), 1)
        row = next((i for i in range(row_count) if ys[i] <= cy <= ys[i + 1]), None)
        col = next((i for i in range(col_count) if xs[i] <= cx <= xs[i + 1]), None)
        if row is not None and col is not None:
            cells[row][col].append({
                "text": item.get("text", ""),
                "confidence": item.get("confidence", 0),
                "box": {k: item.get(k, 0) for k in ("left", "top", "width", "height")},
            })
    rows = []
    for ri, row_cells in enumerate(cells):
        rows.append({
            "row_index": ri,
            "top": ys[ri],
            "bottom": ys[ri + 1],
            "cells": [
                {
                    "column_index": ci,
                    "left": xs[ci],
                    "right": xs[ci + 1],
                    "text": " ".join(part["text"] for part in parts),
                    "confidence": round(sum(part["confidence"] for part in parts) / len(parts), 3) if parts else 0,
                    "parts": parts,
                }
                for ci, parts in enumerate(row_cells)
            ],
        })
    return {"rows": rows, "row_count": row_count, "column_count": col_count}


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
            total_bytes += len(raw)
            if total_bytes > MAX_TOTAL_BYTES:
                raise HTTPException(status_code=413, detail="الحجم الإجمالي للصور يتجاوز 20 ميغابايت.")

            try:
                result = await run_in_threadpool(
                    recognize_one_image,
                    raw,
                    upload.filename or f"image-{index}",
                    index,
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

            # Run a second, sparse-layout OCR pass. PSM 11 treats separated table
            # entries as independent text regions instead of merging whole rows.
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
        "engine": "Tesseract Arabic + English",
        "results": results,
        "notice": "محرك تجريبي خفيف؛ قد لا يقرأ الخط اليدوي العربي أو النقاط بدقة. لا تعتمد النتائج قبل مراجعتها.",
    }
