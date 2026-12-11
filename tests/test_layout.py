"""Tests for the layout engine, crop marks and layout validation."""

import pytest

from trim.geometry import (
    IssueLevel,
    LayoutOptions,
    MarkOptions,
    Rect,
    ScaleMode,
    Unit,
    compute_layout,
    mm,
)

#: A4 in PDF points, exactly as a PDF stores it.
A4 = (595.2755905511812, 841.8897637795275)
#: US Tabloid, 11 x 17 in.
TABLOID = (792.0, 1224.0)


def tabloid(**overrides) -> LayoutOptions:
    """Layout options for US Tabloid paper."""
    return LayoutOptions(paper_width=TABLOID[0], paper_height=TABLOID[1], **overrides)


def overlaps(segment: tuple[float, float, float, float], rect: Rect) -> bool:
    """True when the segment passes through the inside of rect; touching an edge is not inside."""
    x1, y1, x2, y2 = segment
    return (
        min(rect.right, max(x1, x2)) - max(rect.left, min(x1, x2)) > 0
        and min(rect.top, max(y1, y2)) - max(rect.bottom, min(y1, y2)) > 0
    )


def test_acceptance_a4_on_tabloid_at_actual_size():
    layout = compute_layout(*A4, tabloid())

    assert layout.scale == 1.0
    assert layout.content.width == A4[0]
    assert layout.content.height == A4[1]
    assert layout.content.left == (TABLOID[0] - A4[0]) / 2
    assert layout.content.bottom == (TABLOID[1] - A4[1]) / 2

    to_mm = Unit.MILLIMETER.from_points
    assert to_mm(layout.content.left) == pytest.approx(34.7, abs=1e-9)
    assert to_mm(TABLOID[0] - layout.content.right) == pytest.approx(34.7, abs=1e-9)
    assert to_mm(layout.content.bottom) == pytest.approx(67.4, abs=1e-9)
    assert to_mm(TABLOID[1] - layout.content.top) == pytest.approx(67.4, abs=1e-9)


@pytest.mark.parametrize("bleed", [0.0, mm(10)], ids=["no-bleed", "bleed-10mm"])
def test_crop_marks_lie_on_the_trim_edges(bleed):
    """Two marks per corner, on the trim edges, gap = bleed + offset, length 5 mm."""
    layout = compute_layout(*A4, tabloid(bleed=bleed))
    content = layout.content
    left, right, bottom, top = content.left, content.right, content.bottom, content.top
    gap = bleed + mm(2)
    end = gap + mm(5)

    assert len(layout.marks) == 8
    assert layout.marks == (
        (left - end, top, left - gap, top),
        (right + gap, top, right + end, top),
        (left - end, bottom, left - gap, bottom),
        (right + gap, bottom, right + end, bottom),
        (left, top - end, left, top - gap),
        (left, bottom + gap, left, bottom + end),
        (right, top - end, right, top - gap),
        (right, bottom + gap, right, bottom + end),
    )
    keep_clear = content.inflate(bleed)
    for segment in layout.marks:
        assert not overlaps(segment, keep_clear)


def test_full_length_cut_lines_span_the_paper():
    assert compute_layout(*A4, tabloid()).cut_lines == ()

    layout = compute_layout(*A4, tabloid(marks=MarkOptions(full_length=True)))
    paper, content = layout.paper, layout.content
    assert layout.cut_lines == (
        (paper.left, content.top, paper.right, content.top),
        (paper.left, content.bottom, paper.right, content.bottom),
        (content.left, paper.bottom, content.left, paper.top),
        (content.right, paper.bottom, content.right, paper.top),
    )
    # The lines sit on the trim edges, so the short marks would be hidden under
    # them and only the lines are drawn.
    assert layout.marks == ()


def test_fit_scales_into_the_finish_box_and_centres():
    options = LayoutOptions(
        paper_width=200.0,
        paper_height=200.0,
        finish_width=200.0,
        finish_height=200.0,
        scale_mode=ScaleMode.FIT,
    )
    layout = compute_layout(400.0, 200.0, options)

    assert layout.scale == 0.5
    assert layout.content == Rect(0.0, 50.0, 200.0, 100.0)


@pytest.mark.parametrize("percent, factor", [(150.0, 1.5), (200.0, 2.0)])
def test_custom_scale_uses_the_percentage(percent, factor):
    layout = compute_layout(
        200.0,
        100.0,
        tabloid(scale_mode=ScaleMode.CUSTOM, scale_percent=percent),
    )

    assert layout.scale == factor
    assert layout.content.width == 200.0 * factor
    assert layout.content.height == 100.0 * factor


def test_offsets_shift_the_content():
    centred = compute_layout(*A4, tabloid())
    moved = compute_layout(*A4, tabloid(offset_x=mm(10), offset_y=-mm(3)))

    assert centred.content.left == (TABLOID[0] - A4[0]) / 2
    assert centred.content.bottom == (TABLOID[1] - A4[1]) / 2
    assert moved.content.left == centred.content.left + mm(10)
    assert moved.content.bottom == centred.content.bottom - mm(3)
    assert moved.content.width == centred.content.width
    assert moved.content.height == centred.content.height


def test_document_larger_than_the_paper_warns():
    options = LayoutOptions(
        paper_width=mm(105),
        paper_height=mm(148),
        marks=MarkOptions(enabled=False),
    )
    layout = compute_layout(*A4, options)

    assert [issue.level for issue in layout.issues] == [IssueLevel.WARNING]
    assert "larger than the paper" in layout.issues[0].message


def test_crop_marks_running_off_the_paper_warn():
    layout = compute_layout(mm(210), mm(297), LayoutOptions())

    assert [issue.level for issue in layout.issues] == [IssueLevel.WARNING]
    assert "crop marks" in layout.issues[0].message


def test_oversized_bleed_warns():
    options = LayoutOptions(bleed=mm(10), marks=MarkOptions(enabled=False))
    layout = compute_layout(mm(210), mm(297), options)

    assert [issue.level for issue in layout.issues] == [IssueLevel.WARNING]
    assert "bleed" in layout.issues[0].message


def test_crop_marks_outside_the_printable_area_warn():
    layout = compute_layout(
        100.0,
        100.0,
        LayoutOptions(paper_width=200.0, paper_height=300.0),
        printable=Rect(60.0, 60.0, 80.0, 180.0),
    )

    assert [issue.level for issue in layout.issues] == [IssueLevel.WARNING]
    assert "printable area" in layout.issues[0].message


def test_valid_layout_has_no_issues():
    assert compute_layout(*A4, tabloid()).issues == ()
