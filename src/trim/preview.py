"""Live preview: the composed page rendered with Poppler plus preview-only guides.

The page image comes from the exact bytes the exporter produces, so what the
user sees is what gets written to the file.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("Poppler", "0.18")
from gi.repository import Gdk, GObject, GLib, Gtk, Pango, PangoCairo, Poppler

from .geometry import Layout, Rect

#: Room around the sheet, in device pixels, for the dimension labels.
PAGE_MARGIN = 28
MIN_ZOOM = 0.05
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25

#: Pixels per point the page image is rendered at, at most. Above this the
#: surface costs more memory and time than it can show on screen.
MAX_RENDER_SCALE = 2.5
#: Quiet period before re-rendering, so a burst of setting changes renders once.
RENDER_DELAY = 60

TRIM_COLOR = (0.21, 0.52, 0.89, 0.95)
BLEED_COLOR = (0.88, 0.11, 0.14, 0.85)
PRINTABLE_COLOR = (0.55, 0.55, 0.55, 0.85)
PAPER_EDGE = (0.5, 0.5, 0.5, 0.35)


def wheel_zoom_factor(dy: float) -> float:
    """Zoom multiplier for one scroll event; one wheel notch is one ZOOM_STEP."""
    return ZOOM_STEP ** -max(min(dy, 3.0), -3.0)


def render_page(pdf: bytes, scale: float, index: int = 0) -> cairo.ImageSurface:
    """Render one page of `pdf` at `scale` pixels per point."""
    document = Poppler.Document.new_from_bytes(GLib.Bytes.new(pdf), None)
    page = document.get_page(index)
    width, height = page.get_size()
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
    return surface


class Preview(Gtk.ScrolledWindow):
    """Scrollable preview of the composed sheet."""

    __gsignals__ = {
        "offset-changed": (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
    }

    #: Pixels per point of paper. Bindable so every zoom source updates the label.
    zoom = GObject.Property(type=float, default=1.0, minimum=MIN_ZOOM, maximum=MAX_ZOOM)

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
        self._surface_pdf: bytes | None = None
        self._surface_layout: Layout | None = None
        self._surface_scale = 0.0
        self._pinch_zoom = 0.0
        self._drag_origin: tuple[float, float] | None = None
        self._snap_guides: tuple[bool, bool] = (False, False)
        self._token = 0
        self._render_id = 0
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trim-preview")

        self.connect("notify::zoom", self._on_zoom_changed)

        # Ctrl with a wheel or a two-finger swipe zooms; without it the events
        # scroll, so the controller has to run before the scrolled window's own.
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", self._on_scroll)
        self.add_controller(wheel)

        pinch = Gtk.GestureZoom()
        pinch.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        pinch.connect("begin", self._on_pinch_begin)
        pinch.connect("scale-changed", self._on_pinch_scale)
        pinch.connect("end", self._on_pinch_end)
        self.add_controller(pinch)

        drag = Gtk.GestureDrag()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self._area.add_controller(drag)

    def set_layout(self, layout: Layout | None) -> None:
        self._layout = layout
        if self._drag_origin is None:
            self._area.set_cursor_from_name("grab" if layout is not None else None)
        self._resize()
        self._area.queue_draw()

    def set_printable(self, printable: Rect | None) -> None:
        self._printable = printable
        self._area.queue_draw()

    def set_pdf(self, pdf: bytes | None, layout: Layout | None = None) -> None:
        """Show a new composed sheet, keeping the previous frame until it lands."""
        if self._render_id:
            GLib.source_remove(self._render_id)
            self._render_id = 0
        self._pdf = pdf
        if pdf is None:
            self._token += 1
            self._surface = None
            self._surface_pdf = None
            self._surface_layout = None
            self._surface_scale = 0.0
            self._area.queue_draw()
            return
        self._pdf_layout = layout or self._layout
        self._area.queue_draw()
        self._render_now()

    def set_zoom(self, zoom: float) -> None:
        zoom = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        if abs(zoom - self.zoom) < 1e-6:
            return
        self.zoom = zoom

    def _on_zoom_changed(self, *_args: object) -> None:
        self._resize()
        self._area.queue_draw()
        if self._surface is None and self._pdf is not None:
            if self._render_id:
                GLib.source_remove(self._render_id)
                self._render_id = 0
            self._render_now()
        else:
            self._schedule_render()

    def _on_scroll(self, controller: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        if controller.get_unit() == Gdk.ScrollUnit.SURFACE:
            dy /= 40.0
        return self.scroll_zoom(controller.get_current_event_state(), dy)

    def scroll_zoom(self, state: Gdk.ModifierType, dy: float) -> bool:
        """Zoom with Ctrl held, so a plain wheel or swipe still scrolls."""
        if not state & Gdk.ModifierType.CONTROL_MASK or abs(dy) < 1e-6:
            return False
        self.set_zoom(self.zoom * wheel_zoom_factor(dy))
        return True

    def _on_pinch_begin(self, gesture: Gtk.GestureZoom | None, *_args: object) -> None:
        if gesture is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._pinch_zoom = self.zoom

    def _on_pinch_scale(self, gesture: Gtk.GestureZoom, *_args: object) -> None:
        if self._pinch_zoom > 0:
            self.set_zoom(self._pinch_zoom * gesture.get_scale_delta())

    def _on_pinch_end(self, _gesture: Gtk.GestureZoom, *_args: object) -> None:
        self._pinch_zoom = 0.0

    def _on_drag_begin(self, gesture: Gtk.GestureDrag | None, _x: float, _y: float) -> None:
        layout = self._layout
        if layout is None:
            if gesture is not None:
                gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        ox = layout.content.x - (layout.paper.width - layout.content.width) / 2
        oy = layout.content.y - (layout.paper.height - layout.content.height) / 2
        self._drag_origin = (ox, oy)
        self._snap_guides = (False, False)
        self._area.set_cursor_from_name("grabbing")

    def _on_drag_update(self, _gesture: Gtk.GestureDrag | None, dx: float, dy: float) -> None:
        if self._drag_origin is None or self.zoom <= 0:
            return
        start_x, start_y = self._drag_origin
        ox = start_x + dx / self.zoom
        oy = start_y - dy / self.zoom
        snap = min(8.0 / self.zoom, 12.0)
        snap_x = abs(ox) <= snap
        snap_y = abs(oy) <= snap
        if snap_x:
            ox = 0.0
        if snap_y:
            oy = 0.0
        self._snap_guides = (snap_x, snap_y)
        self.emit("offset-changed", ox, oy)

    def _on_drag_end(self, _gesture: Gtk.GestureDrag | None, _dx: float, _dy: float) -> None:
        self._drag_origin = None
        self._snap_guides = (False, False)
        self._area.set_cursor_from_name("grab" if self._layout is not None else None)
        self._area.queue_draw()

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom / ZOOM_STEP)

    def fit(self) -> None:
        layout = self._layout
        if layout is None:
            return
        width = self.get_width()
        height = self.get_height()
        if (width <= 1 or height <= 1) and (parent := self.get_parent()) is not None:
            width = parent.get_width()
            height = parent.get_height()
        if width <= 1 or height <= 1:
            return
        self.set_zoom(
            min(
                (width - 2 * PAGE_MARGIN) / layout.paper.width,
                (height - 2 * PAGE_MARGIN) / layout.paper.height,
            )
        )

    def shutdown(self) -> None:
        """Stop pending renders before the window goes away."""
        if self._render_id:
            GLib.source_remove(self._render_id)
            self._render_id = 0
        self._token += 1
        self._executor.shutdown(wait=False)

    def _resize(self) -> None:
        layout = self._layout
        if layout is None:
            self._area.set_size_request(-1, -1)
            return
        self._area.set_size_request(
            max(1, round(layout.paper.width * self.zoom) + 2 * PAGE_MARGIN),
            max(1, round(layout.paper.height * self.zoom) + 2 * PAGE_MARGIN),
        )

    def _schedule_render(self) -> None:
        if self._render_id:
            GLib.source_remove(self._render_id)
        self._render_id = GLib.timeout_add(RENDER_DELAY, self._render_now)

    def _render_now(self) -> bool:
        self._render_id = 0
        if self._pdf is None or self._layout is None:
            return False
        scale = min(self.zoom * max(self._area.get_scale_factor(), 1), MAX_RENDER_SCALE)
        if (
            self._surface is not None
            and self._surface_pdf is self._pdf
            and abs(scale - self._surface_scale) < 0.01
        ):
            return False

        self._token += 1
        token = self._token
        pdf = self._pdf
        pdf_layout = getattr(self, "_pdf_layout", self._layout)

        def work() -> None:
            try:
                surface = render_page(pdf, scale)
            except Exception:  # a broken render must not kill the preview
                return
            GLib.idle_add(self._deliver, token, surface, scale, pdf_layout)

        self._executor.submit(work)
        return False

    def _deliver(
        self,
        token: int,
        surface: cairo.ImageSurface,
        scale: float,
        layout: Layout | None,
    ) -> bool:
        if token == self._token:
            self._surface = surface
            self._surface_pdf = self._pdf
            self._surface_layout = layout
            self._surface_scale = scale
            self._area.queue_draw()
        return GLib.SOURCE_REMOVE

    def _draw(self, area: Gtk.DrawingArea, context: cairo.Context, width: int, height: int) -> None:
        layout = self._layout
        if layout is None:
            return
        zoom = self.zoom
        paper_width = layout.paper.width * zoom
        paper_height = layout.paper.height * zoom
        left = max(PAGE_MARGIN, (width - paper_width) / 2)
        top = max(PAGE_MARGIN, (height - paper_height) / 2)

        context.set_source_rgb(1.0, 1.0, 1.0)
        context.rectangle(left, top, paper_width, paper_height)
        context.fill()

        # The cached frame is drawn to fill the sheet exactly, so a zoom change
        # shows an already correct layout and only sharpens when the render lands.
        if self._surface is not None:
            pattern = cairo.SurfacePattern(self._surface)
            pattern.set_filter(cairo.FILTER_BILINEAR)
            shift_x = shift_y = 0.0
            sl = self._surface_layout
            if sl is not None and sl.paper == layout.paper and abs(sl.scale - layout.scale) < 1e-6:
                shift_x = (layout.content.x - sl.content.x) * zoom
                shift_y = -(layout.content.y - sl.content.y) * zoom
            context.save()
            context.rectangle(left, top, paper_width, paper_height)
            context.clip()
            context.translate(left + shift_x, top + shift_y)
            context.scale(
                paper_width / self._surface.get_width(),
                paper_height / self._surface.get_height(),
            )
            context.set_source(pattern)
            context.paint()
            context.restore()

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

        if self._drag_origin is not None:
            snap_x, snap_y = self._snap_guides
            context.set_source_rgba(*TRIM_COLOR)
            context.set_dash((4.0, 4.0))
            if snap_x:
                cx = left + paper_width / 2
                context.move_to(cx, top)
                context.line_to(cx, top + paper_height)
                context.stroke()
            if snap_y:
                cy = top + paper_height / 2
                context.move_to(left, cy)
                context.line_to(left + paper_width, cy)
                context.stroke()
            context.set_dash(())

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
