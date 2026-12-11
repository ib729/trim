"""Crop marks as a Cairo vector overlay, later merged into the output PDF."""

from __future__ import annotations

import io

import cairo

from .geometry import Layout, LayoutOptions, mm

#: Dash pattern used for dashed marks and cutting lines.
DASH_PATTERN: tuple[float, float] = (mm(2), mm(1))


def marks_pdf(layout: Layout, options: LayoutOptions) -> bytes:
    """Draw the marks of `layout` as a single-page PDF the size of the paper.

    The overlay uses PDF points, so the marks land exactly on the trim edges
    without any resolution loss.
    """
    marks = options.marks
    buffer = io.BytesIO()
    surface = cairo.PDFSurface(buffer, layout.paper.width, layout.paper.height)
    context = cairo.Context(surface)
    context.set_source_rgb(*marks.color)
    context.set_line_width(marks.thickness)
    context.set_line_cap(cairo.LINE_CAP_BUTT)
    context.set_dash(DASH_PATTERN if marks.dashed else ())

    height = layout.paper.height
    for segment in (*layout.marks, *layout.cut_lines):
        x1, y1, x2, y2 = segment
        # Cairo's PDF surface has a top-left origin, the layout a bottom-left one.
        context.move_to(x1, height - y1)
        context.line_to(x2, height - y2)
        context.stroke()

    surface.finish()
    return buffer.getvalue()
