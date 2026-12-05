# 7ajz

Mobile-first Arabic RTL web app for helping teachers transfer handwritten student marks into Excel workbooks.

## Frontend
- Arabic mobile interface, no login or registration.
- XLSX file selection and worksheet-name inspection.
- Multiple image selection and previews (maximum 10 images, 5 MB each).
- PWA manifest and service worker.
- OCR preview area; browser calls the OCR server only after its URL is configured.

## OCR backend
The FastAPI backend supports:
- **OCR.space Engine 3** as the preferred provider when `OCRSPACE_API_KEY` is configured.
- Azure Document Intelligence Layout as an optional legacy provider.
- Tesseract Arabic + English as a fallback when no cloud key is configured.
- `GET /health` and `POST /api/ocr`.
- Up to 10 images, 5 MB each, 20 MB total at the 7ajz server.
- OCR.space Engine 3 has a 1 MB provider upload limit; 7ajz compresses each image in memory before sending it.
- OCR.space free quota currently lists 1,000 Engine 3 conversions/month, plus a 500 requests/day/IP limit. Provider limits can change; check its current API page.
- Engine 3 can return Markdown tables and text overlays. Coordinates may be less precise than the dedicated layout engines, and the teacher must review every mark.

## Configure OCR.space
1. Get a free API key from https://ocr.space/ocrapi (use the free API key registration link).
2. In Render, open the `sevenajz-ocr` service → Environment.
3. Add `OCRSPACE_API_KEY` with the key you received by email.
4. Save and wait for the automatic deployment.
5. Check `/health`; it should report `OCR.space Engine 3` and `ocrspace_configured: true`.

The API key stays on the backend and is never placed in browser JavaScript. Do not send the key in chat or commit it to GitHub.

## Render hosting
A Render Blueprint is provided in `render.yaml` for a **Free** Docker web service. The free service sleeps after 15 minutes without traffic and wakes in about a minute. It can be restarted by the host. Do not upgrade to a paid plan.

## Privacy and student data
OCR.space's published privacy policy says uploaded documents are deleted after processing, while API access IP addresses are logged for one month. The 7ajz application also does not intentionally persist uploaded images. Hosting providers may retain infrastructure/security logs. Use anonymized test images first and review local consent/privacy requirements before processing identifiable student records.

## Important OCR limitation
OCR.space Engine 3 advertises handwriting and table recognition, including 200+ languages, but this does not guarantee accurate recognition of handwritten Arabic grades in every photo. Engine 3 prioritizes table/text recognition over precise word coordinates. No name or mark should be assigned automatically when uncertain; require teacher confirmation.

## Not implemented yet
- Reliable validation on a representative set of handwritten Arabic mark sheets.
- Subject/criterion/student matching.
- Grade extraction and safe name matching.
- Review/edit workflow and red X insertion.
- Writing a new copy of the original Excel workbook.

Never assign a grade automatically when the name or mark is uncertain; require teacher confirmation.
