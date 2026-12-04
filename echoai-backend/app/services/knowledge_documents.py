"""Extract searchable text from bounded admin uploads, without executing document content."""

from io import BytesIO
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile

from app.services.knowledge import MAX_CHARS, tokens

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_XML_BYTES = 2 * 1024 * 1024
MAX_PDF_PAGES = 40
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx(data: bytes) -> str:
    with ZipFile(BytesIO(data)) as doc:
        part = doc.getinfo("word/document.xml")
        if part.file_size > MAX_XML_BYTES:
            raise ValueError("Expanded Word document is too large")
        with doc.open(part) as stream:
            xml = stream.read(MAX_XML_BYTES + 1)
    # Refuse declarations rather than allow entity expansion. Word XML is UTF-8.
    decoded = xml.decode("utf-8-sig")
    if len(xml) > MAX_XML_BYTES or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", decoded, re.I):
        raise ValueError("Unsupported Word XML")
    root = ElementTree.fromstring(decoded)
    if root.tag != f"{WORD}document":
        raise ValueError("Missing Word document body")
    return "\n".join("".join((node.text or "") if node.tag == f"{WORD}t" else " "
                            for node in paragraph.iter() if node.tag in {f"{WORD}t", f"{WORD}tab", f"{WORD}br"})
                     for paragraph in root.iter(f"{WORD}p"))


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data), strict=True, root_object_recovery_limit=20)
    if reader.is_encrypted or len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError("PDF must be unencrypted and at most 40 pages")
    pages = []
    length = 0
    for page in reader.pages:
        stream = page.get_contents()
        if stream and len(stream.get_data()) > MAX_XML_BYTES:
            raise ValueError("Expanded PDF page is too large")
        page_text = page.extract_text() or ""
        length += len(page_text) + 1
        if length > MAX_CHARS:
            raise ValueError("Extracted PDF text is too large")
        pages.append(page_text)
    return "\n".join(pages)


def parse_document(file: UploadFile) -> tuple[str, bytes, str]:
    name = PurePosixPath((file.filename or "").replace("\\", "/")).name
    if not name or len(name) > 200 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(422, "Invalid document filename")
    extension = PurePosixPath(name).suffix.lower()
    if extension not in {".txt", ".md", ".docx", ".pdf"}:
        raise HTTPException(415, "Upload a UTF-8 TXT, Markdown, DOCX, or PDF document")
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "Knowledge files must be at most 2 MiB")
    if not data:
        raise HTTPException(422, "The uploaded document is empty")
    try:
        if extension == ".pdf":
            from pypdf.errors import PyPdfError
            try:
                text = _pdf(data)
            except (PyPdfError, RecursionError) as error:
                raise ValueError("Unreadable PDF") from error
        elif extension == ".docx":
            text = _docx(data)
        else:
            text = data.decode("utf-8-sig")
    except (ValueError, BadZipFile, KeyError, ElementTree.ParseError, NotImplementedError, RuntimeError, OSError) as error:
        raise HTTPException(422, "Unable to read the document. Use a valid, unencrypted file with selectable text.") from error
    text = text.strip()
    if len(text) > MAX_CHARS:
        raise HTTPException(422, f"Extracted text must be at most {MAX_CHARS:,} characters")
    if not tokens(text, 1) or any(ord(char) < 32 and char not in "\n\r\t\f" for char in text):
        raise HTTPException(422, "No readable text found. Scanned PDFs need OCR before upload.")
    return name, data, text
