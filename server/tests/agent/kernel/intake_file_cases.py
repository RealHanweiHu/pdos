"""Build the synthetic files for the progress_intake file cases (P149, D687).

The real-model harness uploads these bytes through the ordinary original upload, scan and
isolated parse, exactly as the "交一份文件" entry does. Each builder needs only the
standard library and openpyxl, so the bytes stay reproducible without a document writer.
"""

import io
import zipfile
from xml.sax.saxutils import escape


def xlsx(sheets):
    """``sheets``: {title: [[cell, ...], ...]} in sheet order."""
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def pdf(pages):
    """``pages``: [[line, ...], ...]. Native text with the predefined Adobe-GB1 font
    (STSong-Light, UniGB-UCS2-H), so Chinese lines extract as text without embedding."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", None]
    font = 3
    objects += [
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H "
        b"/DescendantFonts [4 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> "
        b"/FontDescriptor 5 0 R /DW 1000 >>",
        b"<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 "
        b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 "
        b"/CapHeight 880 /StemV 93 >>",
    ]
    kids = []
    for lines in pages:
        body = ["BT /F1 12 Tf 16 TL 56 760 Td"]
        for line in lines:
            body.append(f"<{line.encode('utf-16-be').hex().upper()}> Tj T*")
        body.append("ET")
        stream = "\n".join(body).encode("ascii")
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream
                       + b"\nendstream")
        contents = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                       f"/Contents {contents} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>"
                       .encode())
        kids.append(len(objects))
    objects[1] = (f"<< /Type /Pages /Kids [{' '.join(f'{kid} 0 R' for kid in kids)}] "
                  f"/Count {len(kids)} >>").encode()
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n"
              "%%EOF\n".encode())
    return out.getvalue()


_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _paragraph(text):
    return f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"


def docx(blocks):
    """``blocks``: strings are paragraphs; a list of rows (lists of cell strings) is a table."""
    body = []
    for block in blocks:
        if isinstance(block, str):
            body.append(_paragraph(block))
        else:
            rows = "".join("<w:tr>" + "".join(f"<w:tc>{_paragraph(cell)}</w:tc>" for cell in row)
                           + "</w:tr>" for row in block)
            body.append(f"<w:tbl>{rows}</w:tbl>")
    document = (f"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                f"<w:document xmlns:w=\"{_W}\"><w:body>{''.join(body)}</w:body></w:document>")
    parts = {
        "[Content_Types].xml": (
            "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
            "<Default Extension=\"rels\" "
            "ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
            "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
            "<Override PartName=\"/word/document.xml\" ContentType=\"application/"
            "vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/></Types>"),
        "_rels/.rels": (
            "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/"
            "2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>"),
        "word/document.xml": document,
    }
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text.encode("utf-8"))
    return stream.getvalue()


def build(spec):
    """(bytes, filename) for one case's ``file`` entry."""
    kind = spec["kind"]
    if kind == "xlsx":
        return xlsx(spec["sheets"]), spec["filename"]
    if kind == "pdf":
        return pdf(spec["pages"]), spec["filename"]
    if kind == "docx":
        return docx(spec["blocks"]), spec["filename"]
    raise ValueError(f"Unknown file kind {kind!r}")
