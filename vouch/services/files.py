"""Safe upload handling and text extraction."""
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

from flask import current_app
from werkzeug.utils import secure_filename

ALLOWED_EXTENSIONS = {"pdf", "txt", "md", "doc", "docx"}
ALLOWED_MIME = {
    "application/pdf", "text/plain", "text/markdown",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class UploadError(ValueError):
    pass


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_upload(file_storage, *, prefix: str = "doc") -> dict:
    if not file_storage or not file_storage.filename:
        raise UploadError("No file was selected")
    filename = secure_filename(file_storage.filename)
    if not allowed_file(filename):
        raise UploadError("Unsupported file type. Upload PDF, DOC, DOCX, TXT or MD.")
    data = file_storage.read()
    if not data:
        raise UploadError("The uploaded file is empty")
    max_bytes = current_app.config.get("MAX_CONTENT_LENGTH", 15 * 1024 * 1024)
    if len(data) > max_bytes:
        raise UploadError("The file is too large")
    digest = hashlib.sha256(data).hexdigest()
    folder = Path(current_app.config["UPLOAD_FOLDER"])
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{prefix}_{uuid4().hex}_{filename}"
    path = folder / name
    path.write_bytes(data)
    return {
        "stored_path": str(path),
        "original_filename": filename,
        "mime_type": file_storage.mimetype or "",
        "size_bytes": len(data),
        "sha256": digest,
    }


def extract_text(path: str, limit: int = 12000) -> str:
    """Best-effort plain text extraction for AI analysis. Failure is not fatal."""
    p = Path(path)
    suffix = p.suffix.lower()
    try:
        if suffix in {".txt", ".md"}:
            text = p.read_text(encoding="utf-8", errors="ignore")
        elif suffix == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(p))
            text = "\n".join(page.extract_text() or "" for page in reader.pages[:30])
        elif suffix in {".docx", ".doc"}:
            from docx import Document

            doc = Document(str(p))
            text = "\n".join(par.text for par in doc.paragraphs)
            text += "\n" + "\n".join(
                cell.text for table in doc.tables for row in table.rows for cell in row.cells
            )
        else:
            text = ""
    except Exception:
        return ""
    return text[:limit].strip()


def extract_pages(path: str, max_pages: int = 120, limit: int = 120000) -> list[tuple[int, str]]:
    """Extract text per page as (1-based page_number, text) for long-PDF traceability."""
    p = Path(path)
    suffix = p.suffix.lower()
    pages: list[tuple[int, str]] = []
    total_chars = 0
    try:
        if suffix in {".txt", ".md"}:
            raw = p.read_text(encoding="utf-8", errors="ignore")
            # Split long text files into ~3500-char pseudo-pages for chunking
            chunk_size = 3500
            for idx in range(0, min(len(raw), limit), chunk_size):
                pages.append((idx // chunk_size + 1, raw[idx:idx + chunk_size]))
        elif suffix == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(p))
            for idx, page in enumerate(reader.pages[:max_pages], start=1):
                txt = (page.extract_text() or "").strip()
                if not txt:
                    continue
                if total_chars + len(txt) > limit:
                    txt = txt[: max(0, limit - total_chars)]
                pages.append((idx, txt))
                total_chars += len(txt)
                if total_chars >= limit:
                    break
        elif suffix in {".docx", ".doc"}:
            txt = extract_text(path, limit=limit)
            if txt:
                pages.append((1, txt))
    except Exception:
        return []
    return pages
