import io
import os
import time
from collections import defaultdict, deque
from typing import Deque

import pytesseract
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output

APP_VERSION = "0.2.0"
MAX_FILES = 10
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}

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
def health():
    return {
        "ok": True,
        "service": "7ajz-ocr",
        "version": APP_VERSION,
        "engine": "Tesseract Arabic + English",
        "mode": "lightweight-baseline",
    }


@app.post("/api/ocr")
async def recognize_images(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="لم يتم إرسال أي صورة.")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى هو {MAX_FILES} صور.")

    results = []
    total_bytes = 0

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
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            image = ImageOps.exif_transpose(image)
            # Upscale small camera text for a fair lightweight OCR baseline.
            if image.width < 1600:
                ratio = 1600 / image.width
                image = image.resize((1600, int(image.height * ratio)))
        except (UnidentifiedImageError, OSError):
            raise HTTPException(status_code=400, detail=f"تعذر فتح الصورة رقم {index}.")

        try:
            data = pytesseract.image_to_data(
                image,
                lang="ara+eng",
                config="--oem 1 --psm 6",
                output_type=Output.DICT,
            )
            lines_by_key = {}
            for i, word in enumerate(data.get("text", [])):
                value = (word or "").strip()
                try:
                    confidence = float(data["conf"][i])
                except (ValueError, TypeError, KeyError):
                    confidence = -1
                if not value or confidence < 0:
                    continue
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                entry = lines_by_key.setdefault(key, {"words": [], "confidences": []})
                entry["words"].append(value)
                entry["confidences"].append(confidence / 100.0)

            lines = [
                {"text": " ".join(entry["words"]), "confidence": round(sum(entry["confidences"]) / len(entry["confidences"]), 4)}
                for entry in lines_by_key.values()
                if entry["words"]
            ]
            results.append({
                "image": upload.filename or f"image-{index}",
                "lines": lines,
                "line_count": len(lines),
            })
        except Exception:
            raise HTTPException(status_code=500, detail=f"حدث خطأ أثناء قراءة الصورة رقم {index}.")

        del image, raw

    return {
        "ok": True,
        "engine": "Tesseract Arabic + English",
        "results": results,
        "notice": "محرك تجريبي خفيف؛ قد لا يقرأ الخط اليدوي العربي أو النقاط بدقة. لا تعتمد النتائج قبل مراجعتها.",
    }
