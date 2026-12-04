# 7ajz Arabic OCR backend (prototype)

This service runs PaddleOCR's Arabic recognition model on a CPU server.

## Current scope
- Health endpoint: `GET /health`
- OCR endpoint: `POST /api/ocr` with one or more multipart `files` image fields.
- Maximum 20 images, 5 MB each, 30 MB total.
- Arabic OCR output is returned as raw text lines with model confidence.
- No student-name matching, grade interpretation, or Excel writing is performed yet.

## Privacy
Uploaded image bytes are read into memory and are not intentionally written to disk by this application. This does not guarantee that the hosting provider retains no network, security, or infrastructure logs. Use anonymized test images first and review the host's terms before sending real student records.

## Run locally for development
Use Python 3.10 on a CPU machine:

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 7860
```

The first startup downloads OCR model files. This is server-side only; teachers do not install anything on their phones.

## Deployment notes
Build with this folder's Dockerfile. Set `ALLOWED_ORIGINS` to the exact GitHub Pages origin (default: `https://kadri199.github.io`). Free hosting may sleep, impose memory limits, or change its quotas. Confirm the host can accommodate the PaddlePaddle CPU image and model before relying on it.

## Important limitation
PaddleOCR documents an Arabic recognition model, but that does not establish reliable recognition of handwritten school rosters. Test on anonymized handwritten samples and require teacher review before any grade is assigned.
