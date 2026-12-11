"""Tests for units, paper presets and rectangles in trim.geometry."""

from __future__ import annotations

import pytest

from trim.geometry import (
    PAPERS,
    PAPERS_BY_KEY,
    POINTS_PER_MM,
    Rect,
    Unit,
    inch,
    mm,
    paper_for,
)

#: A4 width in points, the reference length for the formatting tests.
A4_WIDTH = mm(210)


def test_mm_and_inch_are_exact_at_reference_points() -> None:
    assert mm(25.4) == 72
    assert inch(11) == 792


def test_millimetre_conversion_matches_the_pdf_value_for_a4() -> None:
    assert Unit.MILLIMETER.to_points(210) == pytest.approx(595.2755905511812, abs=1e-12)


@pytest.mark.parametrize(
    ("unit", "points"),
    [
        pytest.param(Unit.MILLIMETER, POINTS_PER_MM, id="mm"),
        pytest.param(Unit.CENTIMETER, POINTS_PER_MM * 10, id="cm"),
        pytest.param(Unit.INCH, 72.0, id="in"),
        pytest.param(Unit.POINT, 1.0, id="pt"),
    ],
)
def test_unit_is_a_fixed_number_of_points(unit: Unit, points: float) -> None:
    assert unit.points == pytest.approx(points, abs=1e-12)


@pytest.mark.parametrize(
    ("unit", "step"),
    [
        (Unit.MILLIMETER, 1.0),
        (Unit.CENTIMETER, 0.1),
        (Unit.INCH, 0.05),
        (Unit.POINT, 1.0),
    ],
)
def test_unit_step_increments(unit: Unit, step: float) -> None:
    assert unit.step == pytest.approx(step)


@pytest.mark.parametrize("unit", list(Unit), ids=lambda unit: unit.value)
@pytest.mark.parametrize("value", [0.0, 1.0, 25.4, 72.0, 210.0, 595.2755905511812, 792.0, 1000.0])
def test_unit_round_trip_preserves_the_value(unit: Unit, value: float) -> None:
    assert unit.from_points(unit.to_points(value)) == pytest.approx(value, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(
    ("unit", "text"),
    [
        pytest.param(Unit.MILLIMETER, "210.0 mm", id="mm"),
        pytest.param(Unit.CENTIMETER, "21.00 cm", id="cm"),
        pytest.param(Unit.INCH, "8.27 in", id="in"),
        pytest.param(Unit.POINT, "595.3 pt", id="pt"),
    ],
)
def test_unit_format_uses_the_unit_default_digits(unit: Unit, text: str) -> None:
    assert unit.format(A4_WIDTH) == text


def test_unit_format_accepts_a_custom_digit_count() -> None:
    assert Unit.MILLIMETER.format(A4_WIDTH, digits=0) == "210 mm"
    assert Unit.INCH.format(A4_WIDTH, digits=4) == "8.2677 in"


def test_papers_are_the_documented_presets_in_order() -> None:
    assert [paper.key for paper in PAPERS] == [
        "a0",
        "a1",
        "a2",
        "a3",
        "a4",
        "a5",
        "a6",
        "letter",
        "legal",
        "tabloid",
        "ledger",
        "executive",
    ]


@pytest.mark.parametrize(
    ("key", "width", "height"),
    [
        ("a0", mm(841), mm(1189)),
        ("a1", mm(594), mm(841)),
        ("a2", mm(420), mm(594)),
        ("a3", mm(297), mm(420)),
        ("a4", mm(210), mm(297)),
        ("a5", mm(148), mm(210)),
        ("a6", mm(105), mm(148)),
        ("letter", inch(8.5), inch(11)),
        ("legal", inch(8.5), inch(14)),
        ("tabloid", inch(11), inch(17)),
        ("ledger", inch(17), inch(11)),
        ("executive", inch(7.25), inch(10.5)),
    ],
)
def test_paper_sizes_are_the_documented_dimensions(key: str, width: float, height: float) -> None:
    paper = PAPERS_BY_KEY[key]
    assert paper.width == pytest.approx(width, abs=1e-12)
    assert paper.height == pytest.approx(height, abs=1e-12)


def test_paper_for_returns_the_preset_and_falls_back_to_a4() -> None:
    assert paper_for("ledger").key == "ledger"
    assert paper_for("nonsense") is PAPERS_BY_KEY["a4"]


def test_paper_rotated_swaps_the_sides_and_leaves_the_original_alone() -> None:
    a4 = PAPERS_BY_KEY["a4"]
    landscape = a4.rotated()
    assert landscape is not a4
    assert (landscape.width, landscape.height) == (a4.height, a4.width)
    assert (landscape.key, landscape.label) == (a4.key, a4.label)
    assert (a4.width, a4.height) == (mm(210), mm(297))


def test_rect_edges_and_center() -> None:
    rect = Rect(10, 20, 100, 50)
    assert (rect.left, rect.bottom) == (10, 20)
    assert (rect.right, rect.top) == (110, 70)
    assert (rect.center_x, rect.center_y) == (60, 45)


def test_rect_inflate_moves_every_side_by_the_amount() -> None:
    rect = Rect(10, 20, 100, 50)
    grown = rect.inflate(5)
    assert (grown.left, grown.bottom, grown.right, grown.top) == (5, 15, 115, 75)
    assert rect.inflate(-5) == Rect(15, 25, 90, 40)
    assert rect == Rect(10, 20, 100, 50)


def test_rect_contains_inside_and_flush_rects() -> None:
    paper = Rect(0, 0, 595.2755905511812, 841.8897637795277)
    assert paper.contains(Rect(100, 100, 200, 300))
    assert paper.contains(paper)


def test_rect_does_not_contain_a_rect_hanging_over_any_edge() -> None:
    paper = Rect(0, 0, 100, 100)
    assert not paper.contains(Rect(-1, 0, 100, 100))
    assert not paper.contains(Rect(0, -1, 100, 100))
    assert not paper.contains(Rect(0, 0, 101, 100))
    assert not paper.contains(Rect(0, 0, 100, 101))


def test_rect_contains_tolerance_decides_how_far_outside_still_counts() -> None:
    paper = Rect(0, 0, 100, 100)
    hair_outside = Rect(-1e-9, -1e-9, 100, 100)
    assert paper.contains(hair_outside)
    assert not paper.contains(hair_outside, tolerance=0.0)

    half_point_outside = Rect(-0.5, 0, 100, 100)
    assert not paper.contains(half_point_outside)
    assert paper.contains(half_point_outside, tolerance=0.5)
