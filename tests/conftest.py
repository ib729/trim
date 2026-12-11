"""PDF fixtures shared by the test suite.

Each fixture returns a path to a small PDF generated once per session, so tests
get real files with known page boxes instead of mocks.
"""

from __future__ import annotations

from pathlib import Path

import pytest

CONTENT = b"BT /F1 24 Tf 72 700 Td (Trim acceptance page) Tj ET"

A4_BOX = b"/MediaBox [0 0 595.2755905511812 841.8897637795275]"
WIDE_BOX = b"/MediaBox [0 0 400 200]"
A5_BOX = b"/MediaBox [0 0 419.5275590551181 595.2755905511812]"
OFFSET_BOX = b"/MediaBox [100 50 695.2755905511812 891.8897637795275]"
A3_BOX = b"/MediaBox [0 0 842 1191]"


def _write_pdf(path: Path, pages: list[bytes]) -> Path:
    """Write a PDF whose pages are the given dictionary entries."""
    first_page = 5  # catalog, page tree, font and content stream come first
    kids = " ".join(f"{first_page + index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        b" /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(CONTENT), CONTENT),
        *(
            b"<< /Type /Page /Parent 2 0 R %s"
            b" /Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>" % entries
            for entries in pages
        ),
    ]

    output = b"%PDF-1.7\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    startxref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        startxref,
    )
    path.write_bytes(output)
    return path


@pytest.fixture(scope="session")
def a4_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One A4 page with real Helvetica text."""
    return _write_pdf(tmp_path_factory.mktemp("a4") / "a4.pdf", [A4_BOX])


@pytest.fixture(scope="session")
def wide_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One 400 x 200 pt landscape page."""
    return _write_pdf(tmp_path_factory.mktemp("wide") / "wide.pdf", [WIDE_BOX])


@pytest.fixture(scope="session")
def rotated_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The A4 page with /Rotate 90."""
    return _write_pdf(
        tmp_path_factory.mktemp("rotated") / "rotated.pdf", [A4_BOX + b" /Rotate 90"]
    )


@pytest.fixture(scope="session")
def offset_box_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A4-sized page whose MediaBox starts at (100, 50)."""
    return _write_pdf(tmp_path_factory.mktemp("offset") / "offset.pdf", [OFFSET_BOX])


@pytest.fixture(scope="session")
def cropbox_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A3 page whose CropBox selects an A4 area."""
    return _write_pdf(
        tmp_path_factory.mktemp("cropbox") / "cropbox.pdf",
        [A3_BOX + b" /CropBox [100 100 695.28 941.89]"],
    )


@pytest.fixture(scope="session")
def trimbox_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A3 page whose TrimBox is exactly A4."""
    return _write_pdf(
        tmp_path_factory.mktemp("trimbox") / "trimbox.pdf",
        [A3_BOX + b" /TrimBox [0 0 595.2755905511812 841.8897637795275]"],
    )


@pytest.fixture(scope="session")
def mixed_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Three pages: A4, 400 x 200 and A5."""
    return _write_pdf(
        tmp_path_factory.mktemp("mixed") / "mixed.pdf",
        [A4_BOX, WIDE_BOX, A5_BOX],
    )


@pytest.fixture(scope="session")
def text_pdf(a4_pdf: Path) -> Path:
    """The A4 page with text, as the general-purpose input document."""
    return a4_pdf
