# 7ajz

Mobile-first Arabic RTL web app for helping teachers transfer handwritten student marks into Excel workbooks.

## Frontend
- Arabic mobile interface, no login or registration.
- XLSX file selection and worksheet-name inspection.
- Multiple image selection and previews (maximum 20 images, 5 MB each).
- PWA manifest and service worker.
- OCR preview area prepared; browser calls the OCR server only after its URL is configured.

## OCR backend prototype
The `backend/` folder now contains a FastAPI + PaddleOCR Arabic prototype:
- `GET /health`
- `POST /api/ocr` with multipart `files`
- Up to 20 images, 5 MB each, 30 MB total.
- Raw extracted text lines and model confidence are returned.
- Images are processed from memory; the application does not intentionally save uploaded photos.
- A simple per-IP request limit is included.

## Not implemented yet
- OCR service deployment and frontend endpoint configuration.
- Reliable handwriting-specific Arabic recognition validation.
- Subject/criterion/student matching.
- Grade extraction and safe name matching.
- Review/edit workflow and red X insertion.
- Writing a new copy of the original Excel workbook.

## Important limitations
PaddleOCR provides an Arabic text-recognition model, but this does not guarantee accurate recognition of handwritten school rosters or grades. Test with anonymized examples first. Never assign a grade to a student automatically when the name or mark is uncertain; require teacher confirmation.

The free hosting situation is not settled. Some apparently free container hosts now require a paid subscription or a billing account. Do not deploy to a service that can charge unexpectedly. Review the host's terms, quotas, and logs before using real student records.

## Privacy
Uploaded images are not intentionally persisted by the application code. This is not a promise that the hosting provider retains no infrastructure or security logs. Do not upload identifiable student data until the hosting arrangement and applicable consent/privacy requirements have been reviewed.
