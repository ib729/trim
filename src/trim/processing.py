"""Compose source pages and crop marks into a print-ready PDF with pypdf.

The composition keeps text, fonts and vector graphics untouched: the source
page is merged with a transformation matrix, never rasterised.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from functools import lru_cache

from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NullObject,
    RectangleObject,
)

from .cropmarks import marks_stream
from .geometry import EPSILON, Layout, LayoutOptions, Rect, compute_layout

#: Number of parent levels inspected when looking for an inherited page entry.
_MAX_PARENTS = 32
_EXCLUDED_PAGE_KEYS = (
    "/Rotate",
    "/CropBox",
    "/TrimBox",
    "/BleedBox",
    "/ArtBox",
    "/Annots",
)


def _inherited(page: PageObject, key: str) -> object | None:
    """Read an entry that the pages tree may inherit from /Parent."""
    node: object = page
    for _ in range(_MAX_PARENTS):
        try:
            if key in node:  # type: ignore[operator]
                return node[key].get_object()  # type: ignore[index]
            parent = node.get("/Parent")  # type: ignore[attr-defined]
        except (AttributeError, KeyError, TypeError):
            return None
        if parent is None:
            return None
        node = parent.get_object()
    return None


def _to_rect(values: object) -> Rect | None:
    try:
        numbers = [float(value) for value in values]  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return None
    if len(numbers) < 4:
        return None
    x1, y1, x2, y2 = numbers[:4]
    return Rect(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))


def inherited_box(page: PageObject, key: str) -> Rect | None:
    """Read a page box, following /Parent for values inherited from the pages tree."""
    rect = _to_rect(_inherited(page, key))
    if rect is None or rect.width <= EPSILON or rect.height <= EPSILON:
        return None
    return rect


def page_rotation(page: PageObject) -> int:
    value = _inherited(page, "/Rotate")
    try:
        return (int(value) % 360) if value is not None else 0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _intersect(first: Rect, second: Rect) -> Rect | None:
    left = max(first.left, second.left)
    bottom = max(first.bottom, second.bottom)
    right = min(first.right, second.right)
    top = min(first.top, second.top)
    if right - left <= EPSILON or top - bottom <= EPSILON:
        return None
    return Rect(left, bottom, right - left, top - bottom)


def visible_rect(page: PageObject) -> Rect:
    """The area a page is meant to show, in unrotated user space.

    A valid TrimBox wins, then the CropBox, then the MediaBox. Anything that
    escapes the MediaBox is clipped away, as PDF readers do.
    """
    media = inherited_box(page, "/MediaBox") or Rect(0.0, 0.0, 612.0, 792.0)
    for key in ("/TrimBox", "/CropBox"):
        box = inherited_box(page, key)
        if box is None:
            continue
        clipped = _intersect(box, media)
        if clipped is not None:
            return clipped
    return media


@lru_cache(maxsize=1)
def open_reader(data: bytes) -> PdfReader:
    """Parse `data`, reusing the result: pypdf walks the whole page tree eagerly.

    Opening a document, composing a preview page and refitting after a settings
    change all need the same traversal, so doing it once matters on long files.
    """
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        reader.decrypt("")
    return reader


def sizes_from(reader: PdfReader) -> tuple[tuple[float, float], ...]:
    """Visible size in points of every page of an already parsed reader."""
    sizes = []
    for page in reader.pages:
        rect = visible_rect(page)
        if page_rotation(page) in (90, 270):
            sizes.append((rect.height, rect.width))
        else:
            sizes.append((rect.width, rect.height))
    return tuple(sizes)


def page_sizes(data: bytes) -> list[tuple[float, float]]:
    """Visible size in points of every page, rotation and box origins applied."""
    return list(sizes_from(open_reader(data)))


def _placement_ctm(
    rotation: int, scale: float, rect: Rect, content: Rect
) -> tuple[float, float, float, float, float, float]:
    """PDF transformation matrix placing unrotated `rect` (rotated CW by `rotation`) onto `content`."""
    cx, cy = content.x, content.y
    if rotation == 90:
        return (0.0, -scale, scale, 0.0, cx - scale * rect.bottom, cy + scale * rect.right)
    if rotation == 180:
        return (-scale, 0.0, 0.0, -scale, cx + scale * rect.right, cy + scale * rect.top)
    if rotation == 270:
        return (0.0, scale, -scale, 0.0, cx + scale * rect.top, cy - scale * rect.left)
    return (scale, 0.0, 0.0, scale, cx - scale * rect.left, cy - scale * rect.bottom)


def compose_pdf(data: bytes, indexes: Sequence[int], options: LayoutOptions) -> bytes:
    """Build the output PDF for `indexes` with the same geometry as the preview."""
    reader = open_reader(data)
    writer = PdfWriter()
    for index in indexes:
        src = reader.pages[index]
        rotation = page_rotation(src)
        rect = visible_rect(src)
        page_width, page_height = (
            (rect.height, rect.width) if rotation in (90, 270) else (rect.width, rect.height)
        )
        layout = compute_layout(page_width, page_height, options)

        output = writer.add_page(src, excluded_keys=_EXCLUDED_PAGE_KEYS)
        if "/Resources" not in output or isinstance(
            output["/Resources"].get_object(), NullObject
        ):
            resources = _inherited(src, "/Resources")
            output[NameObject("/Resources")] = (
                resources.clone(writer)
                if isinstance(resources, DictionaryObject)
                else DictionaryObject()
            )
        output[NameObject("/MediaBox")] = RectangleObject(
            (0.0, 0.0, layout.paper.width, layout.paper.height)
        )

        a, b, c, d, e, f = _placement_ctm(rotation, layout.scale, rect, layout.content)
        prefix = DecodedStreamObject()
        prefix.set_data(
            (
                f"q\n{a:.6f} {b:.6f} {c:.6f} {d:.6f} {e:.6f} {f:.6f} cm\n"
                f"{rect.x:.6f} {rect.y:.6f} {rect.width:.6f} {rect.height:.6f} re W n\n"
            ).encode()
        )
        suffix = DecodedStreamObject()
        suffix.set_data(b"\nQ\n" + marks_stream(layout, options))

        contents = output.get("/Contents")
        if contents is None:
            existing: list[object] = []
        else:
            obj = contents.get_object()
            if isinstance(obj, NullObject):
                existing = []
            elif isinstance(obj, ArrayObject):
                existing = [
                    item for item in obj if not isinstance(item.get_object(), NullObject)
                ]
            else:
                existing = [contents]

        # PDF requires every entry in a page's /Contents array to be an indirect stream.
        output[NameObject("/Contents")] = ArrayObject(
            [
                item if isinstance(item, IndirectObject) else writer._add_object(item)
                for item in (prefix, *existing, suffix)
            ]
        )

    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def layout_for_page(data: bytes, index: int, options: LayoutOptions) -> Layout:
    """The layout the exporter will produce for one page."""
    width, height = page_sizes(data)[index]
    return compute_layout(width, height, options)
