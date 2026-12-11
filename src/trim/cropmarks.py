"""Crop marks as raw PDF vector operators appended to the composed page."""

from __future__ import annotations

from .geometry import Layout, LayoutOptions, mm

#: Dash pattern used for dashed marks and cutting lines.
DASH_PATTERN: tuple[float, float] = (mm(2), mm(1))


def marks_stream(layout: Layout, options: LayoutOptions) -> bytes:
    """PDF content-stream operators for the marks of `layout`."""
    marks = options.marks
    if not marks.enabled or not (layout.marks or layout.cut_lines):
        return b""
    red, green, blue = marks.color
    dash = (
        f"[{DASH_PATTERN[0]:.6f} {DASH_PATTERN[1]:.6f}] 0 d"
        if marks.dashed
        else "[] 0 d"
    )
    lines = [
        "q",
        f"{red:.6f} {green:.6f} {blue:.6f} RG",
        f"{marks.thickness:.6f} w",
        "0 J",
        dash,
    ]
    for x1, y1, x2, y2 in (*layout.marks, *layout.cut_lines):
        lines.append(f"{x1:.6f} {y1:.6f} m {x2:.6f} {y2:.6f} l")
    lines.extend(("S", "Q"))
    return ("\n".join(lines) + "\n").encode()
