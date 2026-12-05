import io
import logging
import os
import subprocess
import time
from collections import defaultdict, deque
from typing import Deque

import pytesseract
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output
from starlette.concurrency import run_in_threadpool

APP_VERSION = "0.3.5"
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


@app.post("/api/ocr")
async def recognize_images(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="لم يتم إرسال أي صورة.")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى هو {MAX_FILES} صور.")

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

            results.append(result)
            del raw

    return {
        "ok": True,
        "engine": "Tesseract Arabic + English",
        "results": results,
        "notice": "محرك تجريبي خفيف؛ قد لا يقرأ الخط اليدوي العربي أو النقاط بدقة. لا تعتمد النتائج قبل مراجعتها.",
    }
