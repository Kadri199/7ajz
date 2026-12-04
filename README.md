# 7ajz

Mobile-first Arabic RTL web app for helping teachers transfer handwritten student marks into Excel workbooks.

## Implemented in this first commit
- Arabic mobile interface.
- XLSX file selection and workbook worksheet-name inspection.
- Multiple image selection and previews (maximum 20 images, 5 MB each).
- PWA manifest and basic app-shell service worker.
- No login or registration.

## Not implemented yet
Handwriting OCR, material/criterion/student matching, server-side processing, red X insertion, manual review, and final Excel export are not implemented. The interface explicitly tells users that analysis is not ready; it must not pretend that files were processed.

## Planned architecture
- Static frontend hosted on GitHub Pages.
- Separate server-side OCR endpoint using a free-tier provider or open-source model.
- Never put provider API keys in browser JavaScript.
- Process uploaded student data temporarily; do not store it permanently.
- Uncertain marks must be flagged with a red X and reviewed by the teacher.
