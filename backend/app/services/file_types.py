"""Accepts PDF, Word (.docx) and text. The content must agree with the file name's extension."""

import codecs
import zipfile
from pathlib import PurePosixPath
from typing import IO

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_CHUNK = 64 * 1024


class UnsupportedType(Exception):
    pass


def _is_docx(content: IO[bytes]) -> bool:
    try:
        # Reads the list of entries only; nothing is unpacked.
        with zipfile.ZipFile(content) as archive:
            names = {name.lower() for name in archive.namelist()}
    except (zipfile.BadZipFile, NotImplementedError, ValueError):
        return False
    if any(name.endswith("vbaproject.bin") for name in names):  # macros
        return False
    return {"[content_types].xml", "word/document.xml"} <= names


def _is_text(content: IO[bytes]) -> bool:
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        while chunk := content.read(_CHUNK):
            if b"\x00" in chunk:
                return False
            decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def content_type_of(name: str, content: IO[bytes]) -> str:
    """Leaves content at its start."""
    extension = PurePosixPath(name).suffix.lower()
    content.seek(0)
    if extension == ".pdf" and content.read(5) == b"%PDF-":
        content_type = "application/pdf"
    elif extension == ".docx" and _is_docx(content):
        content_type = DOCX
    elif extension in (".txt", ".md") and _is_text(content):
        content_type = "text/plain" if extension == ".txt" else "text/markdown"
    else:
        raise UnsupportedType
    content.seek(0)
    return content_type
