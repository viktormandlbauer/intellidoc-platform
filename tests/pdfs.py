"""PDFs generated for tests; no test corpus is committed (CONTRIBUTING.md)."""

import io

from pypdf import PdfWriter


def pdf_bytes(*, pages: int = 1, title: str = "IntelliDoc test document") -> bytes:
    """A valid PDF with blank pages; different titles give different checksums."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Title": title})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def password_protected_pdf_bytes() -> bytes:
    """A PDF that cannot be opened without its user password (REQ-DOC-2)."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt(user_password="open-sesame", owner_password="owner", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def owner_password_only_pdf_bytes() -> bytes:
    """An encrypted PDF with permissions but no user password: opens without a password."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt(user_password="", owner_password="owner", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def zero_page_pdf_bytes() -> bytes:
    """A well-formed PDF whose page tree is empty."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [] /Count 0 >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


TEXT_FILE_BYTES = b"This is a plain text file renamed to .pdf.\n" * 20


def _escape(text: str) -> bytes:
    """A PDF literal string in WinAnsiEncoding (Latin-1 covers German umlauts)."""
    raw = text.encode("latin-1")
    return raw.replace(b"\\", rb"\\").replace(b"(", rb"\(").replace(b")", rb"\)")


def text_pdf_bytes(pages: list[list[str]], *, title: str = "IntelliDoc text document") -> bytes:
    """A born-digital PDF with a text layer: one list of lines per page, in Helvetica.

    The first line of each page is set larger, so layout analysis can treat it as a heading.
    """
    page_count = len(pages)
    # Objects: 1 catalog, 2 page tree, 3 font, 4 info, then per page a page and a content stream.
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % (5 + 2 * i) for i in range(page_count)), page_count),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Title (%s) >>" % _escape(title),
    ]
    for lines in pages:
        content = bytearray(b"BT\n")
        y = 780
        for index, line in enumerate(lines):
            size = 18 if index == 0 else 11
            content += b"/F1 %d Tf\n1 0 0 1 72 %d Tm\n(%s) Tj\n" % (size, y, _escape(line))
            y -= 30 if index == 0 else 16
        content += b"ET\n"
        page_number = len(objects) + 1
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (page_number + 1)
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), bytes(content)))
    return _assemble(objects, info=4)


def _assemble(objects: list[bytes], *, info: int | None = None) -> bytes:
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    info_entry = b" /Info %d 0 R" % info if info else b""
    out += b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        info_entry,
        xref,
    )
    return bytes(out)


def scanned_pdf_bytes(pages: list[list[str]], *, dpi: int = 200) -> bytes:
    """A PDF whose pages are images of printed lines, without a text layer (AC-5.5).

    Rendered with Pillow's built-in scalable font, so no font file is needed.
    """
    from PIL import Image, ImageDraw, ImageFont  # only the OCR tests need it

    width, height = int(8.27 * dpi), int(11.69 * dpi)
    images = []
    for lines in pages:
        image = Image.new("L", (width, height), color=255)
        draw = ImageDraw.Draw(image)
        y = dpi
        for index, line in enumerate(lines):
            font = ImageFont.load_default(size=int(dpi * (0.25 if index == 0 else 0.16)))
            draw.text((dpi, y), line, fill=0, font=font)
            y += int(dpi * (0.5 if index == 0 else 0.3))
        images.append(image)
    buffer = io.BytesIO()
    images[0].save(buffer, "PDF", resolution=dpi, save_all=True, append_images=images[1:])
    return buffer.getvalue()
