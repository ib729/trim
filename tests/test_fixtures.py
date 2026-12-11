"""Every PDF fixture is a real file with the page boxes other tests rely on."""

from __future__ import annotations

import pytest
from pypdf import PdfReader

A4 = (595.2755905511812, 841.8897637795275)
WIDE = (400.0, 200.0)
A5 = (419.5275590551181, 595.2755905511812)

PDF_FIXTURES = [
    ("a4_pdf", [A4]),
    ("wide_pdf", [WIDE]),
    ("rotated_pdf", [A4]),
    ("offset_box_pdf", [A4]),
    ("cropbox_pdf", [(842.0, 1191.0)]),
    ("trimbox_pdf", [(842.0, 1191.0)]),
    ("mixed_pdf", [A4, WIDE, A5]),
    ("text_pdf", [A4]),
]


@pytest.mark.parametrize(("name", "sizes"), PDF_FIXTURES)
def test_fixture_is_a_pdf_with_expected_media_boxes(name, sizes, request):
    path = request.getfixturevalue(name)

    assert path.is_file()
    assert path.read_bytes().startswith(b"%PDF-")
    pages = PdfReader(path).pages
    assert len(pages) == len(sizes)
    for page, (width, height) in zip(pages, sizes):
        assert page.mediabox.width == pytest.approx(width, abs=1e-6)
        assert page.mediabox.height == pytest.approx(height, abs=1e-6)


def test_rotated_page_carries_rotate_entry(rotated_pdf):
    page = PdfReader(rotated_pdf).pages[0]

    assert page["/Rotate"] == 90
    assert page.mediabox.width == pytest.approx(A4[0], abs=1e-6)


def test_offset_media_box_origin(offset_box_pdf):
    box = PdfReader(offset_box_pdf).pages[0].mediabox

    assert box.left == pytest.approx(100, abs=1e-6)
    assert box.bottom == pytest.approx(50, abs=1e-6)
    assert box.right == pytest.approx(100 + A4[0], abs=1e-6)
    assert box.top == pytest.approx(50 + A4[1], abs=1e-6)


def test_crop_box_is_inset_in_media_box(cropbox_pdf):
    page = PdfReader(cropbox_pdf).pages[0]

    assert [float(value) for value in page.cropbox] == pytest.approx(
        [100, 100, 695.28, 941.89], abs=1e-6
    )
    assert page.mediabox.right == pytest.approx(842, abs=1e-6)


def test_trimbox_is_a4(trimbox_pdf):
    page = PdfReader(trimbox_pdf).pages[0]

    assert "/TrimBox" in page
    assert page.trimbox.width == pytest.approx(A4[0], abs=1e-6)
    assert page.trimbox.height == pytest.approx(A4[1], abs=1e-6)


def test_a4_page_has_helvetica_resource_and_text(a4_pdf):
    page = PdfReader(a4_pdf).pages[0]

    font = page["/Resources"]["/Font"]["/F1"].get_object()
    assert font["/BaseFont"] == "/Helvetica"
    assert "Trim acceptance page" in page.extract_text()


def test_text_pdf_is_the_a4_page(a4_pdf, text_pdf):
    assert text_pdf == a4_pdf
