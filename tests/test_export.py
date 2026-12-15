"""End-to-end checks on the exported PDF: page boxes, marks and vector content."""

from __future__ import annotations

import io
import math
from pathlib import Path

import cairo
import gi
import pytest
from pypdf import PdfReader

gi.require_version("Poppler", "0.18")
from gi.repository import Poppler

from trim.geometry import MarkOptions, ScaleMode, compute_layout, inch, mm
from trim.processing import compose_pdf, page_sizes, visible_rect

A4 = (mm(210), mm(297))
TABLOID = (inch(11), inch(17))


def options(**overrides) -> object:
    """A4 on US Tabloid at actual size, with marks thick enough to sample."""
    defaults = dict(
        paper_width=TABLOID[0],
        paper_height=TABLOID[1],
        finish_width=A4[0],
        finish_height=A4[1],
        scale_mode=ScaleMode.ACTUAL,
        marks=MarkOptions(thickness=1.0),
    )
    defaults.update(overrides)
    from trim.geometry import LayoutOptions

    return LayoutOptions(**defaults)


def read(data: bytes) -> PdfReader:
    return PdfReader(io.BytesIO(data))


def render(data: bytes, tmp_path: Path, zoom: float = 2.0) -> cairo.ImageSurface:
    path = Path(tmp_path) / "rendered.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    document = Poppler.Document.new_from_file(f"file://{path}", None)
    page = document.get_page(0)
    width, height = page.get_size()
    surface = cairo.ImageSurface(
        cairo.FORMAT_ARGB32, math.ceil(width * zoom), math.ceil(height * zoom)
    )
    context = cairo.Context(surface)
    context.set_source_rgb(1.0, 1.0, 1.0)
    context.paint()
    context.scale(zoom, zoom)
    page.render(context)
    return surface


def dark_at(surface: cairo.ImageSurface, x: float, y: float, zoom: float = 2.0) -> bool:
    """Read the pixel at a layout point (origin bottom-left, points)."""
    width = surface.get_width()
    height = surface.get_height()
    stride = surface.get_stride()
    column = min(max(int(x * zoom), 0), width - 1)
    row = min(max(int((surface.get_height() / zoom - y) * zoom), 0), height - 1)
    data = bytes(surface.get_data())
    offset = row * stride + column * 4
    blue, green, red = data[offset : offset + 3]
    return (red + green + blue) / 3 < 110


def test_page_sizes_follow_trimbox_cropbox_and_rotation(
    trimbox_pdf: Path, cropbox_pdf: Path, rotated_pdf: Path, offset_box_pdf: Path
) -> None:
    # A TrimBox narrower than the A3 MediaBox wins, so the finished size is A4.
    assert page_sizes(trimbox_pdf.read_bytes()) == [
        pytest.approx((A4[0], A4[1]), abs=1e-6)
    ]
    # A CropBox inside the MediaBox is clipped to the visible area.
    assert page_sizes(cropbox_pdf.read_bytes()) == [
        pytest.approx((595.28, 841.89), abs=1e-2)
    ]
    # Rotation moves the content, so the visible size is landscape.
    assert page_sizes(rotated_pdf.read_bytes()) == [
        pytest.approx((A4[1], A4[0]), abs=1e-6)
    ]
    # A nonzero page box origin does not change the visible size.
    assert page_sizes(offset_box_pdf.read_bytes()) == [
        pytest.approx((A4[0], A4[1]), abs=1e-6)
    ]


def test_export_media_box_is_exact_tabloid(a4_pdf: Path) -> None:
    reader = read(compose_pdf(a4_pdf.read_bytes(), [0], options()))
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(TABLOID[0], abs=0)
    assert float(box.height) == pytest.approx(TABLOID[1], abs=0)
    assert box.left == 0 and box.bottom == 0


def test_export_keeps_text_and_fonts(a4_pdf: Path) -> None:
    reader = read(compose_pdf(a4_pdf.read_bytes(), [0], options()))
    page = reader.pages[0]
    assert "Trim acceptance page" in page.extract_text()
    fonts = page["/Resources"]["/Font"]
    assert any(
        fonts[key].get_object()["/BaseFont"] == "/Helvetica" for key in fonts
    )


def test_crop_marks_land_exactly_on_the_trim_corners(a4_pdf: Path, tmp_path: Path) -> None:
    layout = compute_layout(A4[0], A4[1], options())
    surface = render(compose_pdf(a4_pdf.read_bytes(), [0], options()), tmp_path)

    # Two marks per corner, eight in total, each centred on its trim edge.
    for x1, y1, x2, y2 in layout.marks:
        assert dark_at(surface, (x1 + x2) / 2, (y1 + y2) / 2), (x1, y1, x2, y2)

    # Nothing is drawn inside the finished document near its corners.
    inset = mm(1)
    for point in (
        (layout.content.left + inset, layout.content.top - inset),
        (layout.content.right - inset, layout.content.top - inset),
        (layout.content.left + inset, layout.content.bottom + inset),
        (layout.content.right - inset, layout.content.bottom + inset),
    ):
        assert not dark_at(surface, *point)


def test_offset_page_box_composes_to_the_same_placement(
    a4_pdf: Path, offset_box_pdf: Path, tmp_path: Path
) -> None:
    layout = compute_layout(A4[0], A4[1], options())
    plain = render(compose_pdf(a4_pdf.read_bytes(), [0], options()), tmp_path)
    offset = render(
        compose_pdf(offset_box_pdf.read_bytes(), [0], options()), tmp_path / "offset"
    )
    for x1, y1, x2, y2 in layout.marks:
        centre = ((x1 + x2) / 2, (y1 + y2) / 2)
        assert dark_at(plain, *centre)
        assert dark_at(offset, *centre)


def test_rotated_page_is_placed_landscape(a4_pdf: Path, rotated_pdf: Path, tmp_path: Path) -> None:
    # A rotated A4 is 297 mm wide, so it needs the landscape Tabloid sheet.
    landscape = (inch(17), inch(11))
    rotated_options = options(paper_width=landscape[0], paper_height=landscape[1])
    rotated = compute_layout(A4[1], A4[0], rotated_options)
    surface = render(compose_pdf(rotated_pdf.read_bytes(), [0], rotated_options), tmp_path)
    for x1, y1, x2, y2 in rotated.marks:
        assert dark_at(surface, (x1 + x2) / 2, (y1 + y2) / 2)
    assert rotated.content.width == pytest.approx(A4[1], abs=1e-9)
    assert rotated.content.left == pytest.approx((landscape[0] - A4[1]) / 2, abs=1e-9)


def test_bleed_pushes_the_marks_outward(a4_pdf: Path, tmp_path: Path) -> None:
    bleed = mm(10)
    plain_layout = compute_layout(A4[0], A4[1], options())
    bleed_layout = compute_layout(A4[0], A4[1], options(bleed=bleed))
    surface = render(
        compose_pdf(a4_pdf.read_bytes(), [0], options(bleed=bleed)), tmp_path
    )
    x1, y1, x2, y2 = bleed_layout.marks[0]
    assert dark_at(surface, (x1 + x2) / 2, (y1 + y2) / 2)
    # The same place is empty once the bleed gap is honoured.
    x1, y1, x2, y2 = plain_layout.marks[0]
    assert not dark_at(surface, (x1 + x2) / 2, (y1 + y2) / 2)


def test_marks_can_be_switched_off(a4_pdf: Path, tmp_path: Path) -> None:
    layout = compute_layout(A4[0], A4[1], options(marks=MarkOptions(enabled=False)))
    assert layout.marks == ()
    surface = render(
        compose_pdf(
            a4_pdf.read_bytes(), [0], options(marks=MarkOptions(enabled=False, thickness=1.0))
        ),
        tmp_path,
    )
    edge = (mm(210) / 2, mm(297))
    assert not dark_at(surface, *edge)


def test_content_is_clipped_to_the_visible_page_area(a4_pdf: Path) -> None:
    content = compose_pdf(a4_pdf.read_bytes(), [0], options())
    page = read(content).pages[0]
    normalized = b" ".join(page.get_contents().get_data().split())
    # The clip is the visible page area in the source space, transformed by the
    # placement matrix, so nothing outside the finished document can leak.
    clip = f"{A4[0]:.6f} {A4[1]:.6f} re W n".encode()
    assert clip in normalized
    assert b" cm" in normalized


def test_multipage_export_keeps_each_page_its_own_size(mixed_pdf: Path) -> None:
    reader = read(compose_pdf(mixed_pdf.read_bytes(), [0, 1, 2], options()))
    assert len(reader.pages) == 3
    for page in reader.pages:
        assert float(page.mediabox.width) == pytest.approx(TABLOID[0], abs=0)
        assert float(page.mediabox.height) == pytest.approx(TABLOID[1], abs=0)
    widths = [
        compute_layout(*size, options()).content.width
        for size in page_sizes(mixed_pdf.read_bytes())
    ]
    assert widths == pytest.approx([A4[0], 400.0, mm(148)], abs=1e-9)


def test_visible_rect_prefers_trimbox(trimbox_pdf: Path) -> None:
    page = read(trimbox_pdf.read_bytes()).pages[0]
    rect = visible_rect(page)
    assert (rect.x, rect.y) == pytest.approx((0.0, 0.0))
    assert rect.width == pytest.approx(A4[0], abs=1e-6)
    assert rect.height == pytest.approx(A4[1], abs=1e-6)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_compose_pdf_handles_all_page_rotations_and_mark_styles(
    a4_pdf: Path, tmp_path: Path, rotation: int
) -> None:
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject

    writer = PdfWriter()
    page = writer.add_page(read(a4_pdf.read_bytes()).pages[0])
    if rotation:
        page[NameObject("/Rotate")] = NumberObject(rotation)
    buf = io.BytesIO()
    writer.write(buf)

    opts = options(
        paper_width=TABLOID[1] if rotation in (90, 270) else TABLOID[0],
        paper_height=TABLOID[0] if rotation in (90, 270) else TABLOID[1],
        marks=MarkOptions(thickness=1.0, full_length=True),
    )
    composed = compose_pdf(buf.getvalue(), [0], opts)
    out_page = read(composed).pages[0]
    assert "Trim acceptance page" in out_page.extract_text()
    assert out_page.get("/Rotate", 0) == 0
    surface = render(composed, tmp_path / f"rot-{rotation}")
    w, h = (A4[1], A4[0]) if rotation in (90, 270) else A4
    layout = compute_layout(w, h, opts)
    for x1, y1, x2, y2 in layout.cut_lines:
        assert dark_at(surface, (x1 + x2) / 2, (y1 + y2) / 2)
    dashed_pdf = compose_pdf(
        buf.getvalue(),
        [0],
        options(
            paper_width=opts.paper_width,
            paper_height=opts.paper_height,
            marks=MarkOptions(thickness=1.0, dashed=True, full_length=True),
        ),
    )
    assert b"] 0 d" in read(dashed_pdf).pages[0].get_contents().get_data()


def _assert_indirect_contents(data: bytes) -> None:
    from pypdf.generic import ArrayObject, IndirectObject, StreamObject

    reader = read(data)
    for page in reader.pages:
        assert "/Resources" in page
        contents = page.raw_get("/Contents")
        assert isinstance(contents, ArrayObject)
        assert len(contents) >= 2
        for entry in contents:
            assert isinstance(entry, IndirectObject)
            assert isinstance(entry.get_object(), StreamObject)
    # Direct streams inside a /Contents array break strict viewers like PDFKit.
    assert b"/Contents [ <<" not in data


def test_export_uses_indirect_content_streams(a4_pdf: Path) -> None:
    _assert_indirect_contents(compose_pdf(a4_pdf.read_bytes(), [0], options()))


def test_export_handles_empty_indirect_array_duplicate_and_owner_encrypted_pdfs() -> None:
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject

    # Page without /Contents or /Resources.
    blank_writer = PdfWriter()
    blank = blank_writer.add_blank_page(595, 842)
    del blank["/Resources"]
    buf = io.BytesIO()
    blank_writer.write(buf)
    _assert_indirect_contents(compose_pdf(buf.getvalue(), [0], options()))

    # Indirect /Contents array and duplicate page export.
    array_writer = PdfWriter()
    array_writer.add_blank_page(595, 842)
    s1 = DecodedStreamObject()
    s1.set_data(b"0 0 100 100 re f")
    s2 = DecodedStreamObject()
    s2.set_data(b"10 10 50 50 re S")
    array_ref = array_writer._add_object(
        ArrayObject([array_writer._add_object(s1), array_writer._add_object(s2)])
    )
    array_writer.pages[0][NameObject("/Contents")] = array_ref
    buf = io.BytesIO()
    array_writer.write(buf)
    composed = compose_pdf(buf.getvalue(), [0, 0], options())
    assert len(read(composed).pages) == 2
    _assert_indirect_contents(composed)

    # Owner-password-only encrypted PDF (empty user password).
    enc_writer = PdfWriter()
    enc_writer.add_blank_page(595, 842)
    enc_writer.encrypt("", "owner")
    buf = io.BytesIO()
    enc_writer.write(buf)
    _assert_indirect_contents(compose_pdf(buf.getvalue(), [0], options()))
