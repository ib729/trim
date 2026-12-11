"""Image files: pixel size, recorded print resolution and one-page PDF output.

`dpi` reads the metadata block of each format itself, so Trim knows how large
a picture really is without decoding its pixels; GdkPixbuf only runs when a
page is drawn.
"""

from __future__ import annotations

import struct
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import cairo
import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

IMAGE_EXTENSIONS: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")

_MAGIC_PNG = b"\x89PNG\r\n\x1a\n"
_MAGIC_JPEG = b"\xff\xd8"
_MAGIC_TIFF = (b"II*\x00", b"MM\x00*")
_JFIF = b"JFIF\x00"
_EXIF = b"Exif\x00\x00"
_METRES_PER_INCH = 0.0254
_CENTIMETRES_PER_INCH = 2.54


def pixel_size(path: str | Path) -> tuple[int, int]:
    """Image width and height in pixels, from the file header."""
    info = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if info is None or info[1] <= 0:
        raise ValueError(f"Unrecognised image: {path}")
    return info[1], info[2]


def dpi(path: str | Path) -> tuple[float, float] | None:
    """Physical resolution in dots per inch, or None when the file does not say."""
    try:
        with open(path, "rb") as file:
            head = file.read(8)
            if head.startswith(_MAGIC_PNG):
                return _png_dpi(file)
            if head.startswith(_MAGIC_JPEG):
                return _jpeg_dpi(file)
            if head.startswith(_MAGIC_TIFF):
                return _tiff_dpi(file)
    except (OSError, struct.error, ValueError):
        pass
    return None  # WebP and unknown files record no physical resolution


def _image_surface(path: str | Path, size: tuple[int, int] | None = None) -> tuple[cairo.ImageSurface, bytearray | None]:
    """Build a Cairo surface for `path`, avoiding PNG re-encoding when possible."""
    with open(path, "rb") as file:
        head = file.read(8)
    if head.startswith(_MAGIC_JPEG):
        w, h = size or pixel_size(path)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        surface.set_mime_data(cairo.MIME_TYPE_JPEG, Path(path).read_bytes())
        return surface, None
    if head.startswith(_MAGIC_PNG):
        try:
            return cairo.ImageSurface.create_from_png(str(path)), None
        except cairo.Error:
            pass
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    w, h = pixbuf.get_width(), pixbuf.get_height()
    channels = pixbuf.get_n_channels()
    if pixbuf.get_bits_per_sample() == 8 and pixbuf.get_rowstride() == w * channels:
        raw = pixbuf.get_pixels()
        if channels == 3 or (channels == 4 and raw[3::4].count(255) == w * h):
            buf = bytearray(w * h * 4)
            buf[0::4] = raw[2::channels]
            buf[1::4] = raw[1::channels]
            buf[2::4] = raw[0::channels]
            return cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_RGB24, w, h, w * 4), buf
    _, encoded = pixbuf.save_to_bufferv("png")
    return cairo.ImageSurface.create_from_png(BytesIO(bytes(encoded))), None


def render_pdf(
    path: str | Path, width: float, height: float, size: tuple[int, int] | None = None
) -> bytes:
    """A one-page PDF, `width` x `height` points, with the image filling it.

    The image is embedded once at its own pixel size and placed by the page
    transform, so no pixel is thrown away before it reaches the printer.
    """
    image, _backing = _image_surface(path, size)
    buffer = BytesIO()
    surface = cairo.PDFSurface(buffer, width, height)
    context = cairo.Context(surface)
    context.scale(width / image.get_width(), height / image.get_height())
    context.set_source_surface(image, 0, 0)
    context.paint()
    surface.finish()
    return buffer.getvalue()


def _read_exact(file: BinaryIO, count: int) -> bytes | None:
    data = file.read(count)
    return data if len(data) == count else None


def _png_dpi(file: BinaryIO) -> tuple[float, float] | None:
    file.seek(len(_MAGIC_PNG))
    while (header := _read_exact(file, 8)) is not None:
        length, kind = struct.unpack(">I4s", header)
        if kind == b"pHYs" and length == 9:
            data = _read_exact(file, 9)
            if data is None:
                return None
            x, y, unit = struct.unpack(">IIB", data)
            return (x * _METRES_PER_INCH, y * _METRES_PER_INCH) if unit == 1 else None
        file.seek(length + 4, 1)  # chunk data and CRC
    return None


def _jpeg_dpi(file: BinaryIO) -> tuple[float, float] | None:
    file.seek(len(_MAGIC_JPEG))
    while (marker := _read_exact(file, 2)) is not None:
        if marker[0] != 0xFF or marker[1] in (0xD8, 0xDA, 0xD9):
            return None  # image data or end of file, no density header found
        size = _read_exact(file, 2)
        if size is None:
            return None
        size = struct.unpack(">H", size)[0] - 2
        if size < 0:
            return None
        if marker[1] not in (0xE0, 0xE1):
            file.seek(size, 1)
            continue
        payload = _read_exact(file, size)
        if payload is None:
            return None
        if marker[1] == 0xE0 and payload.startswith(_JFIF) and len(payload) >= 12:
            unit, x, y = struct.unpack(">BHH", payload[7:12])
            if unit == 0 or not x or not y:
                return None  # aspect ratio only
            factor = _CENTIMETRES_PER_INCH if unit == 2 else 1.0
            return x * factor, y * factor
        if marker[1] == 0xE1 and payload.startswith(_EXIF):
            return _tiff_dpi(BytesIO(payload[len(_EXIF) :]))
    return None


def _tiff_dpi(file: BinaryIO) -> tuple[float, float] | None:
    """Resolution tags of the first IFD, from TIFF or an EXIF block."""
    file.seek(0)
    header = _read_exact(file, 8)
    if header is None:
        return None
    order = {b"II": "<", b"MM": ">"}.get(header[:2])
    if order is None or struct.unpack(order + "H", header[2:4])[0] != 42:
        return None
    file.seek(struct.unpack(order + "I", header[4:])[0])
    first = _read_exact(file, 2)
    if first is None:
        return None
    values: dict[int, float] = {}
    unit = 2  # TIFF's default when the tag is absent
    for _ in range(struct.unpack(order + "H", first)[0]):
        entry = _read_exact(file, 12)
        if entry is None:
            break
        tag, kind, _, raw = struct.unpack(order + "HHI4s", entry)
        if tag == 0x0128:
            unit = struct.unpack(order + "H", raw[:2])[0]
        elif tag in (0x011A, 0x011B) and kind == 5:
            position = file.tell()
            file.seek(struct.unpack(order + "I", raw)[0])
            rational = _read_exact(file, 8)
            file.seek(position)
            if rational is not None:
                numerator, denominator = struct.unpack(order + "II", rational)
                if denominator:
                    values[tag] = numerator / denominator
    factor = {2: 1.0, 3: _CENTIMETRES_PER_INCH}.get(unit)
    if factor is None or 0x011A not in values or 0x011B not in values:
        return None
    return values[0x011A] * factor, values[0x011B] * factor
