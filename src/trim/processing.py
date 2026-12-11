"""Compose source pages and crop marks into a print-ready PDF with pypdf.

The composition keeps text, fonts and vector graphics untouched: the source
page is merged with a transformation matrix, never rasterised.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from functools import lru_cache

from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject

from .cropmarks import marks_pdf
from .geometry import EPSILON, Layout, LayoutOptions, Rect, compute_layout

#: Number of parent levels inspected when looking for an inherited page entry.
_MAX_PARENTS = 32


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
    return PdfReader(io.BytesIO(data))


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


def _number(value: float) -> str:
    """Format a float for a PDF content stream without scientific notation."""
    text = f"{value:.8f}".rstrip("0").rstrip(".")
    return text or "0"


def _clip_to(page: PageObject, rect: Rect) -> None:
    """Restrict the page content to `rect`, in the page's own space."""
    before = DecodedStreamObject()
    before.set_data(
        (
            "q\n"
            f"{_number(rect.x)} {_number(rect.y)} "
            f"{_number(rect.width)} {_number(rect.height)} re W n\n"
        ).encode()
    )
    after = DecodedStreamObject()
    after.set_data(b"\nQ\n")
    contents = page.get("/Contents")
    existing = list(contents) if isinstance(contents, ArrayObject) else [contents]
    page[NameObject("/Contents")] = ArrayObject([before, *existing, after])


def compose_pdf(data: bytes, indexes: Sequence[int], options: LayoutOptions) -> bytes:
    """Build the output PDF for `indexes` with the same geometry as the preview."""
    reader = open_reader(data)
    writer = PdfWriter()
    for index in indexes:
        # pypdf only transforms pages that belong to a writer, so stage the page.
        staging = PdfWriter()
        source = staging.add_page(reader.pages[index])
        source.transfer_rotation_to_content()
        rect = visible_rect(source)
        layout = compute_layout(rect.width, rect.height, options)
        _clip_to(source, rect)

        output = writer.add_blank_page(width=layout.paper.width, height=layout.paper.height)
        scale = layout.scale
        output.merge_transformed_page(
            source,
            (
                scale,
                0.0,
                0.0,
                scale,
                layout.content.x - rect.x * scale,
                layout.content.y - rect.y * scale,
            ),
        )
        if options.marks.enabled:
            overlay_writer = PdfWriter()
            overlay = overlay_writer.add_page(
                PdfReader(io.BytesIO(marks_pdf(layout, options))).pages[0]
            )
            output.merge_page(overlay)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def layout_for_page(data: bytes, index: int, options: LayoutOptions) -> Layout:
    """The layout the exporter will produce for one page."""
    width, height = page_sizes(data)[index]
    return compute_layout(width, height, options)
