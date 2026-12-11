"""Live preview: the composed page rendered with Poppler plus preview-only guides.

The page image comes from the exact bytes the exporter produces, so what the
user sees is what gets written to the file.
"""

from __future__ import annotations

import math
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("Poppler", "0.18")
from gi.repository import GLib, Gtk, Pango, PangoCairo, Poppler

from .geometry import Layout, Rect

#: Room around the sheet, in device pixels, for the dimension labels.
PAGE_MARGIN = 28
MIN_ZOOM = 0.05
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25

TRIM_COLOR = (0.21, 0.52, 0.89, 0.95)
BLEED_COLOR = (0.88, 0.11, 0.14, 0.85)
PRINTABLE_COLOR = (0.55, 0.55, 0.55, 0.85)
PAPER_EDGE = (0.5, 0.5, 0.5, 0.35)


def render_page(pdf: bytes, zoom: float, device_scale: float, index: int = 0) -> cairo.ImageSurface:
    """Render one page of `pdf` at `zoom` pixels per point."""
    handle, path = tempfile.mkstemp(suffix=".pdf", prefix="trim-preview-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(pdf)
        document = Poppler.Document.new_from_file(f"file://{path}", None)
        page = document.get_page(index)
        width, height = page.get_size()
        scale = zoom * device_scale
        surface = cairo.ImageSurface(
            cairo.FORMAT_ARGB32,
            max(1, math.ceil(width * scale)),
            max(1, math.ceil(height * scale)),
        )
        context = cairo.Context(surface)
        context.set_source_rgb(1.0, 1.0, 1.0)
        context.paint()
        context.scale(scale, scale)
        page.render(context)
        surface.set_device_scale(device_scale, device_scale)
        return surface
    finally:
        os.unlink(path)


class Preview(Gtk.ScrolledWindow):
    """Scrollable preview of the composed sheet."""

    def __init__(self) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self._area = Gtk.DrawingArea()
        self._area.set_draw_func(self._draw)
        self.set_child(self._area)
        self._layout: Layout | None = None
        self._printable: Rect | None = None
        self._pdf: bytes | None = None
        self._surface: cairo.ImageSurface | None = None
        self._zoom = 1.0
        self._token = 0
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trim-preview")

    @property
    def zoom(self) -> float:
        return self._zoom

    def set_layout(self, layout: Layout | None) -> None:
        self._layout = layout
        self._resize()
        self._area.queue_draw()

    def set_printable(self, printable: Rect | None) -> None:
        self._printable = printable
        self._area.queue_draw()

    def set_pdf(self, pdf: bytes | None) -> None:
        self._pdf = pdf
        self._surface = None
        self._area.queue_draw()
        self._render()

    def set_zoom(self, zoom: float) -> None:
        zoom = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        if abs(zoom - self._zoom) < 1e-6:
            return
        self._zoom = zoom
        self._resize()
        self._render()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom / ZOOM_STEP)

    def fit(self) -> None:
        layout = self._layout
        if layout is None:
            return
        width = self.get_width()
        height = self.get_height()
        if width <= 1 or height <= 1:
            return
        self.set_zoom(
            min(
                (width - 2 * PAGE_MARGIN) / layout.paper.width,
                (height - 2 * PAGE_MARGIN) / layout.paper.height,
            )
        )

    def _resize(self) -> None:
        layout = self._layout
        if layout is None:
            self._area.set_size_request(-1, -1)
            return
        self._area.set_size_request(
            max(1, round(layout.paper.width * self._zoom) + 2 * PAGE_MARGIN),
            max(1, round(layout.paper.height * self._zoom) + 2 * PAGE_MARGIN),
        )

    def _render(self) -> None:
        if self._pdf is None or self._layout is None:
            return
        self._token += 1
        token = self._token
        pdf = self._pdf
        zoom = self._zoom
        device_scale = self._area.get_scale_factor()

        def work() -> None:
            try:
                surface = render_page(pdf, zoom, device_scale)
            except Exception:  # a broken render must not kill the preview
                return
            GLib.idle_add(self._deliver, token, surface)

        self._executor.submit(work)

    def _deliver(self, token: int, surface: cairo.ImageSurface) -> bool:
        if token == self._token:
            self._surface = surface
            self._area.queue_draw()
        return GLib.SOURCE_REMOVE

    def _draw(self, area: Gtk.DrawingArea, context: cairo.Context, width: int, height: int) -> None:
        layout = self._layout
        if layout is None:
            return
        zoom = self._zoom
        paper_width = layout.paper.width * zoom
        paper_height = layout.paper.height * zoom
        left = max(PAGE_MARGIN, (width - paper_width) / 2)
        top = max(PAGE_MARGIN, (height - paper_height) / 2)

        context.set_source_rgb(1.0, 1.0, 1.0)
        context.rectangle(left, top, paper_width, paper_height)
        context.fill()

        if self._surface is not None:
            context.set_source_surface(self._surface, left, top)
            context.paint()

        context.set_line_width(1.0)
        context.set_source_rgba(*PAPER_EDGE)
        context.rectangle(left + 0.5, top + 0.5, paper_width - 1, paper_height - 1)
        context.stroke()

        def to_device(rect: Rect) -> tuple[float, float, float, float]:
            return (
                left + rect.x * zoom,
                top + (layout.paper.height - rect.top) * zoom,
                rect.width * zoom,
                rect.height * zoom,
            )

        if self._printable is not None:
            context.set_source_rgba(*PRINTABLE_COLOR)
            context.set_dash((2.0, 3.0))
            context.rectangle(*to_device(self._printable))
            context.stroke()

        if layout.bleed is not None:
            context.set_source_rgba(*BLEED_COLOR)
            context.set_dash((4.0, 3.0))
            context.rectangle(*to_device(layout.bleed))
            context.stroke()

        context.set_source_rgba(*TRIM_COLOR)
        context.set_dash(())
        context.rectangle(*to_device(layout.content))
        context.stroke()

        unit = layout.unit
        self._label(
            area,
            context,
            f"{unit.format(layout.paper.width)} × {unit.format(layout.paper.height)}",
            left,
            top - 6,
        )
        content_top = top + (layout.paper.height - layout.content.top) * zoom
        self._label(
            area,
            context,
            f"{unit.format(layout.content.width)} × {unit.format(layout.content.height)}",
            left + layout.content.x * zoom,
            min(content_top + layout.content.height * zoom + 4, top + paper_height - 14),
            color=TRIM_COLOR,
        )

    def _label(
        self,
        area: Gtk.DrawingArea,
        context: cairo.Context,
        text: str,
        x: float,
        y: float,
        color: tuple[float, float, float, float] = (0.4, 0.4, 0.4, 0.9),
    ) -> None:
        pango_layout = area.create_pango_layout(text)
        description = Pango.FontDescription()
        description.set_size(9 * Pango.SCALE)
        pango_layout.set_font_description(description)
        context.set_source_rgba(*color)
        context.move_to(max(x, 2), max(y, 2))
        PangoCairo.show_layout(context, pango_layout)
