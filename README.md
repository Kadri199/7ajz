# 7ajz

Mobile-first Arabic RTL web app for helping teachers transfer handwritten student marks into Excel workbooks.

## Frontend
- Arabic mobile interface, no login or registration.
- XLSX file selection and worksheet-name inspection.
- Multiple image selection and previews (maximum 10 images, 5 MB each).
- PWA manifest and service worker.
- OCR preview area; browser calls the OCR server only after its URL is configured.

## OCR backend — lightweight test stage
The `backend/` folder contains a FastAPI API using Tesseract Arabic + English as a lightweight baseline:
- `GET /health`
- `POST /api/ocr` with multipart `files`
- Up to 10 images, 5 MB each, 20 MB total.
- Extracted text lines and estimated OCR confidence are returned.
- Images are decoded and processed in memory; application code does not intentionally save uploaded photos.
- A simple per-IP request limit is included.

A Render Blueprint is provided in `render.yaml` for a **Free** Docker web service. The free service sleeps after 15 minutes without traffic and wakes in about a minute. It can be restarted by the host. Do not upgrade to a paid plan.

## Important OCR limitation
Tesseract is a lightweight baseline and is mainly suited to printed text. It may perform poorly on handwritten Arabic names and handwritten grades. This deployment is only to test the endpoint and compare recognition on anonymized sample images; it is not yet suitable for transferring real marks. Do not treat its confidence value as proof that a name or grade is correct.

## Not implemented yet
- Live OCR server deployment and frontend endpoint configuration.
- Reliable handwriting-specific Arabic recognition validation.
- Subject/criterion/student matching.
- Grade extraction and safe name matching.
- Review/edit workflow and red X insertion.
- Writing a new copy of the original Excel workbook.

## Privacy
Uploaded images are not intentionally persisted by the application code. This does not guarantee that the hosting provider retains no infrastructure or security logs. Use anonymized examples first. Do not upload identifiable student records until the hosting arrangement and applicable consent/privacy requirements have been reviewed.

Never assign a grade automatically when the name or mark is uncertain; require teacher confirmation.


## Azure Document Intelligence (optional OCR provider)
- Configure the Render environment variables `AZURE_DI_ENDPOINT` and `AZURE_DI_KEY` to enable Azure's `prebuilt-layout` model.
- The API key is read only by the backend and is never sent to the browser.
- When both variables are present, `POST /api/ocr` uses Azure Layout and returns detected lines, words, and table cells. Otherwise it falls back to Tesseract.
- Azure F0 accepts files up to 4 MB. The frontend upload limit is therefore 4 MB per image.
- Create the Azure resource using the Free (F0) pricing tier only. Do not switch to Standard (S0) without explicit approval.
- Azure supports Arabic in its handwritten Layout language list, but handwriting recognition is not guaranteed. Every extracted mark still requires teacher review.
