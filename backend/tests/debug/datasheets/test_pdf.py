"""Datasheet PDF tests: page choice, and the text read from small PDFs built
here."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.features.debug.datasheets import pdf


def test_choose_sends_every_page_with_text_when_it_fits():
    assert pdf.choose(["Features", "", "1 Pin description\nVDD"], budget=1000) == [1, 3]


def test_choose_prefers_core_headings_and_drops_unwanted_pages():
    filler = "x" * 50
    plain = [
        "Features\n" + filler,  # p.1 always leads
        "1 Introduction\n" + filler,
        "Revision history\n" + filler,
        "4 Pin descriptions\n" + filler,
        "Table 9. Pin definitions (continued)\n" + filler,
        "6 Electrical characteristics\n" + filler,
        "7 Package information\n" + filler,
    ]
    budget = sum(len(t) for t in plain[:2]) + len(plain[3]) * 3  # four pages' worth
    assert pdf.choose(plain, budget) == [1, 4, 5, 6]


def test_continued_page_ranks_with_the_page_it_continues():
    plain = ["Features", "3 Pinout", "lots of rows (continued)", "1 Introduction"]
    assert pdf._ranked(plain)[:3] == [1, 2, 3]


def test_heading_only_scoring_ignores_reset_columns_in_register_tables():
    # A register table's "Reset" column on a long prose line isn't a section.
    register = "Bits 31:0 Reset value 0x0000 " + "y" * 100
    assert pdf._score(register) == 0
    assert pdf._score("2.4 Reset and boot") == 3


def _tiny_pdf(pages: list[str]) -> bytes:
    """A valid PDF, one Helvetica line per page ("" = an empty page)."""
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
    ]
    font = 3 + 2 * n
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def test_read_returns_numbered_pages_and_skips_empty_ones(tmp_path: Path):
    path = tmp_path / "sheet.pdf"
    path.write_bytes(_tiny_pdf(["BOOT0 selects the boot mode", "", "VDD 2.4 to 3.6 V"]))
    pages = pdf.read(path)
    assert [p.number for p in pages] == [1, 3]
    assert "BOOT0" in pages[0].text and "3.6 V" in pages[1].text


def test_read_of_a_scan_is_empty(tmp_path: Path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(_tiny_pdf(["", ""]))
    assert pdf.read(path) == []


def test_reads_from_several_threads_at_once_take_turns(tmp_path: Path):
    # PDFium crashes the process (segfault) on concurrent use; FactReader
    # reads a board's datasheets from worker threads in parallel.
    paths = []
    for i in range(8):
        path = tmp_path / f"sheet{i}.pdf"
        path.write_bytes(_tiny_pdf([f"PIN{i} page {n}" for n in range(1, 4)]))
        paths.append(path)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(pdf.read, paths * 8))
    assert all(len(pages) == 3 for pages in results)
