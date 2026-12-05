# Project Echo — Knowledge Library & Document Management Test Report

**Test Date:** 2026-12-06  
**Environment:** Windows, Python 3.14.4, FastAPI + SQLite3 (`echo_memory.db`), Adaption Labs Responses API (`qwen3.5-397b`)

## 1. Automated Suite Summary (`tests/test_echo.py` + `tests/test_library.py`)

Command: `.venv\Scripts\python.exe -m pytest -v` — **16 passed**

| # | Workflow Requirement | Verification Method | Result |
|---|----------------------|---------------------|--------|
| 1 | Upload PDF | `test_all_formats_upload_extraction_indexing_crud_and_persistence` + live Adaption PDF test | **PASSED** |
| 2 | Upload DOCX | `test_all_formats_upload_extraction_indexing_crud_and_persistence` (`python-docx`) | **PASSED** |
| 3 | Upload TXT (+ MD, CSV) | `test_all_formats_upload_extraction_indexing_crud_and_persistence` | **PASSED** |
| 4 | Upload PPTX | `test_all_formats_upload_extraction_indexing_crud_and_persistence` (`python-pptx`) | **PASSED** |
| 5 | Upload XLSX (+ DOC) | `test_all_formats_upload_extraction_indexing_crud_and_persistence` (`openpyxl` / RTF & OLE2 `.doc`) | **PASSED** |
| 6 | Upload multiple documents | Multi-file `POST /api/library/upload` batch (7 files) | **PASSED** |
| 7 | Reject unsupported file types | `.exe` & spoofed `.pdf` header rejected with HTTP `400` | **PASSED** |
| 8 | Reject oversized files | `> ECHO_MAX_UPLOAD_MB` rejected with HTTP `413` | **PASSED** |
| 9 | Extract document text | Page/slide/sheet/section extraction verified across all 8 formats | **PASSED** |
| 10 | Process and index documents | Real status stages (`uploaded` → `extracting` → `chunking` → `indexing` → `indexed`); scanned PDFs flagged `ocr_required` + `failed` | **PASSED** |
| 11 | Search documents | DB search + category + file type + status filters (`GET /api/library/documents`) | **PASSED** |
| 12 | Open and preview documents | `GET /api/library/documents/{id}` + `/preview` inline PDF & text preview | **PASSED** |
| 13 | Download original files | `GET /api/library/documents/{id}/download` byte-for-byte match | **PASSED** |
| 14 | Ask Adaption AI about a document | `POST /api/library/chat` (`mode="single_document"`) tested both mocked & live with `qwen3.5-397b` | **PASSED** |
| 15 | Ask Adaption AI across multiple documents | `POST /api/library/chat` (`mode="all_documents"`) across PDF + DOCX | **PASSED** |
| 16 | Verify source citations | Title, `page_number`, `section_label`, and `excerpt` returned & verified | **PASSED** |
| 17 | Delete a document | `DELETE /api/library/documents/{id}` removes DB record & physical file | **PASSED** |
| 18 | Verify associated chunks removed | `document_chunks` verified empty (`[]`) after delete; retry replaces chunks cleanly | **PASSED** |
| 19 | Test access isolation between users | `alice` vs `bob` (`X-Echo-User`) verified HTTP `403` across view/download/delete/chat | **PASSED** |
| 20 | Refresh website & verify persistence | Re-initialized `create_app` against persisted SQLite DB & storage directory | **PASSED** |

## 2. Live Adaption AI Document RAG Verification

- Uploaded generated 2-page PDF (`astronex_q4.pdf`) via `POST /api/library/upload` → `200 OK`, `processing_status: "indexed"`, `chunk_count: 2`.
- Queried `POST /api/library/chat` against `https://api.prod.adaptionlabs.ai/api/v1/responses` → `200 OK`, `model: "qwen3.5-397b"`, `20838ms`, citing `[ASTRO NEX Q4 Report, p. 1]` and `[ASTRO NEX Q4 Report, p. 2]` under strict Direct Findings / Interpretation separation.
