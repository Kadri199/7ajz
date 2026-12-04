import io
import os
import time
from collections import defaultdict, deque
from typing import Deque

import numpy as np
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, UnidentifiedImageError
from paddleocr import PaddleOCR

APP_VERSION = "0.1.0"
MAX_FILES = 20
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}

app = FastAPI(
    title="7ajz OCR API",
    version=APP_VERSION,
    description="Temporary in-memory Arabic OCR endpoint for 7ajz."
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

# A small per-process guard against accidental or abusive repeated requests.
_requests: dict[str, Deque[float]] = defaultdict(deque)
RATE_LIMIT = 5
RATE_WINDOW_SECONDS = 60

# The OCR engine loads its model once at startup. Uploaded photos are never written
# to disk by this application; they are decoded from memory and discarded per request.
ocr_engine = None


@app.on_event("startup")
def load_ocr_model():
    global ocr_engine
    ocr_engine = PaddleOCR(
        use_angle_cls=True,
        lang="ar",
        use_gpu=False,
        show_log=False,
    )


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
    return {"ok": True, "service": "7ajz-ocr", "version": APP_VERSION, "model": "PaddleOCR Arabic"}


@app.post("/api/ocr")
async def recognize_images(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="لم يتم إرسال أي صورة.")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى هو {MAX_FILES} صورة.")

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
            raise HTTPException(status_code=413, detail="الحجم الإجمالي للصور يتجاوز 30 ميغابايت.")

        try:
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            image_array = np.asarray(image)
        except (UnidentifiedImageError, OSError):
            raise HTTPException(status_code=400, detail=f"تعذر فتح الصورة رقم {index}.")

        try:
            output = ocr_engine.ocr(image_array, cls=True) if ocr_engine else None
            lines = []
            for page in output or []:
                for item in page or []:
                    if len(item) >= 2 and item[1]:
                        text, confidence = item[1][0], float(item[1][1])
                        lines.append({
                            "text": text,
                            "confidence": round(confidence, 4),
                        })
            results.append({
                "image": upload.filename or f"image-{index}",
                "lines": lines,
                "line_count": len(lines),
            })
        except Exception:
            # Do not return internal paths, model details, or stack traces to users.
            raise HTTPException(status_code=500, detail=f"حدث خطأ أثناء قراءة الصورة رقم {index}.")

        # Release references to image bytes before processing the next file.
        del image_array, image, raw

    return {
        "ok": True,
        "engine": "PaddleOCR Arabic",
        "results": results,
        "notice": "هذه قراءة أولية للنص وليست مطابقة نهائية للأسماء أو العلامات.",
    }
