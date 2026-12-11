"""Tests for image metadata parsing and one-page PDF rendering."""

from __future__ import annotations

import struct
import zlib
from io import BytesIO

import pytest
from pypdf import PdfReader

from trim import images


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _png(phys: bytes = b"") -> bytes:
    """A 1x1 RGB PNG, carrying a pHYs chunk when `phys` is given."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + (_chunk(b"pHYs", phys) if phys else b"")
        + _chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + _chunk(b"IEND", b"")
    )


def _jpeg(units: int, x: int = 72, y: int = 72) -> bytes:
    """A JPEG reduced to its JFIF header and end marker."""
    jfif = b"JFIF\x00\x01\x02" + bytes([units]) + struct.pack(">HH", x, y) + b"\x00\x00"
    return b"\xff\xd8\xff\xe0" + struct.pack(">H", len(jfif) + 2) + jfif + b"\xff\xd9"


def _tiff(resolution: float, unit: int = 2) -> bytes:
    """A little-endian TIFF whose first IFD holds only the resolution tags."""
    rationals = struct.pack("<II", round(resolution * 100), 100) * 2
    values = 8 + 2 + 3 * 12 + 4
    entries = (
        struct.pack("<HHII", 0x011A, 5, 1, values)
        + struct.pack("<HHII", 0x011B, 5, 1, values + 8)
        + struct.pack("<HHII", 0x0128, 3, 1, unit)
    )
    return (
        b"II*\x00"
        + struct.pack("<I", 8)
        + struct.pack("<H", 3)
        + entries
        + struct.pack("<I", 0)
        + rationals
    )


def _image_matrix(content: bytes) -> list[float]:
    """The transform in effect where the image is drawn: the last `cm` before `Do`."""
    tokens = content.split()
    drawn = tokens.index(b"Do")
    placed = max(i for i, token in enumerate(tokens[:drawn]) if token == b"cm")
    return [float(value) for value in tokens[placed - 6 : placed]]


def test_png_phys_gives_dpi(tmp_path):
    path = tmp_path / "300.png"
    path.write_bytes(_png(struct.pack(">IIB", 11811, 11811, 1)))
    assert images.dpi(path) == pytest.approx((300, 300), rel=1e-4)


def test_png_without_phys_has_no_dpi(tmp_path):
    path = tmp_path / "plain.png"
    path.write_bytes(_png())
    assert images.dpi(path) is None


def test_jpeg_jfif_density(tmp_path):
    path = tmp_path / "72.jpg"
    path.write_bytes(_jpeg(1))
    assert images.dpi(path) == pytest.approx((72, 72))


def test_jpeg_jfif_dots_per_centimetre(tmp_path):
    path = tmp_path / "cm.jpg"
    path.write_bytes(_jpeg(2, 118, 118))
    assert images.dpi(path) == pytest.approx((118 * 2.54, 118 * 2.54))


def test_jpeg_jfif_aspect_ratio_only(tmp_path):
    path = tmp_path / "ratio.jpg"
    path.write_bytes(_jpeg(0, 1, 1))
    assert images.dpi(path) is None


def test_jpeg_exif_density_without_jfif(tmp_path):
    exif = b"Exif\x00\x00" + _tiff(300)
    path = tmp_path / "exif.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + b"\xff\xd9")
    assert images.dpi(path) == pytest.approx((300, 300))


def test_tiff_density(tmp_path):
    path = tmp_path / "300.tif"
    path.write_bytes(_tiff(300))
    assert images.dpi(path) == pytest.approx((300, 300))


def test_broken_files_have_no_dpi(tmp_path):
    garbage = tmp_path / "garbage.png"
    garbage.write_bytes(b"this is not an image")
    truncated = tmp_path / "short.png"
    truncated.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4s", 9, b"pHYs") + b"\x00\x00")
    cut = tmp_path / "cut.jpg"
    cut.write_bytes(b"\xff\xd8\xff\xe0\x00")
    assert images.dpi(garbage) is None
    assert images.dpi(truncated) is None
    assert images.dpi(cut) is None
    assert images.dpi(tmp_path / "missing.png") is None


def test_pixel_size(tmp_path):
    path = tmp_path / "one.png"
    path.write_bytes(_png())
    assert images.pixel_size(path) == (1, 1)


def test_render_pdf_has_requested_page(tmp_path):
    path = tmp_path / "one.png"
    path.write_bytes(_png())
    data = images.render_pdf(path, 200, 100)
    assert data.startswith(b"%PDF")
    page = PdfReader(BytesIO(data)).pages[0]
    assert float(page.mediabox.width) == pytest.approx(200)
    assert float(page.mediabox.height) == pytest.approx(100)
    embedded = [item.get_object() for item in page["/Resources"]["/XObject"].values()]
    assert [int(i["/Width"]) for i in embedded if i["/Subtype"] == "/Image"] == [1]
    placement = _image_matrix(page.get_contents().get_data())
    assert placement == pytest.approx([200, 0, 0, -100, 0, 100])


def test_render_pdf_fast_paths_for_jpeg_and_tiff(tmp_path):
    from gi.repository import GdkPixbuf, GLib

    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(b"\xff\x00\x00\x00\xff\x00\x00\x00\xff\xff\xff\x00"),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        2,
        2,
        6,
    )
    for ext, fmt in [("jpg", "jpeg"), ("tif", "tiff")]:
        path = tmp_path / f"sample.{ext}"
        pixbuf.savev(str(path), fmt, [], [])
        data = images.render_pdf(path, 144, 72, (2, 2))
        page = PdfReader(BytesIO(data)).pages[0]
        assert float(page.mediabox.width) == pytest.approx(144)
        assert float(page.mediabox.height) == pytest.approx(72)
        embedded = [item.get_object() for item in page["/Resources"]["/XObject"].values()]
        assert [int(i["/Width"]) for i in embedded if i["/Subtype"] == "/Image"] == [2]
        if ext == "jpg":
            assert [i.get("/Filter") for i in embedded if i["/Subtype"] == "/Image"] == ["/DCTDecode"]


def test_jpeg_exif_orientation_rotates_dimensions_and_pdf(tmp_path):
    from gi.repository import GdkPixbuf, GLib

    # 4x2 asymmetric RGB image saved as JPEG, then an APP1 EXIF Orientation=6 (90° CW) injected.
    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(bytes([255, 0, 0] * 4 + [0, 0, 255] * 4)),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        4,
        2,
        12,
    )
    _, raw_jpg = pixbuf.save_to_bufferv("jpeg", ["quality"], ["95"])
    raw_jpg = bytes(raw_jpg)
    # Little-endian TIFF header + 1 IFD entry: tag 0x0112 (Orientation), SHORT (3), count 1, value 6.
    ifd = (
        b"II*\x00"
        + struct.pack("<I", 8)
        + struct.pack("<H", 1)
        + struct.pack("<HHII", 0x0112, 3, 1, 6)
        + struct.pack("<I", 0)
    )
    exif = b"Exif\x00\x00" + ifd
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    path = tmp_path / "oriented.jpg"
    path.write_bytes(raw_jpg[:2] + app1 + raw_jpg[2:])

    assert images.pixel_size(path) == (2, 4)
    pdf = images.render_pdf(path, 72, 144, (2, 4))
    page = PdfReader(BytesIO(pdf)).pages[0]
    embedded = [item.get_object() for item in page["/Resources"]["/XObject"].values()]
    assert [(int(i["/Width"]), int(i["/Height"])) for i in embedded if i["/Subtype"] == "/Image"] == [(2, 4)]
