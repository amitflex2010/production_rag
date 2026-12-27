"""Builds small PDF and Word files for tests."""

import io
import zipfile

from docx import Document
from pypdf import PdfReader, PdfWriter

# (text, size, bold)
Line = tuple[str, int, bool]


def pdf(*pages: list[Line]) -> bytes:
    """A PDF with one text line per entry, using the built-in Helvetica fonts."""
    objects: list[bytes] = [b"", b""]  # catalog and page tree, filled in below
    for name in ("Helvetica", "Helvetica-Bold"):
        objects.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} >>".encode())
    kids = []
    for lines in pages:
        drawn = []
        y = 800
        for text, size, bold in lines:
            y -= size + 6
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            drawn.append(f"BT /F{2 if bold else 1} {size} Tf 72 {y} Td ({escaped}) Tj ET")
        stream = "\n".join(drawn).encode("latin-1")
        content = len(objects) + 2
        kids.append(f"{len(objects) + 1} 0 R")
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()

    out = io.BytesIO(b"")
    out.write(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n%s\nendobj\n" % (number, body))
    start = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % offset for offset in offsets))
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1))
    out.write(b"startxref\n%d\n%%%%EOF\n" % start)
    return out.getvalue()


def encrypted(data: bytes, user_password: str) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=user_password, owner_password="owner", algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx(*blocks: tuple[str, object]) -> bytes:
    """Blocks are ("Heading 1", text), ("Normal", text) or ("table", rows)."""
    document = Document()
    for style, value in blocks:
        if style == "table":
            rows: list[list[str]] = value  # type: ignore[assignment]
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            for row, cells in zip(table.rows, rows, strict=True):
                for cell, text in zip(row.cells, cells, strict=True):
                    cell.text = text
        else:
            document.add_paragraph(str(value), style=style)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def with_huge_entry(data: bytes, megabytes: int) -> bytes:
    """Small on disk, huge when unpacked."""
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as archive:
        with archive.open("word/huge.xml", "w") as entry:
            for _ in range(megabytes):
                entry.write(b" " * (1024 * 1024))
    return out.getvalue()
