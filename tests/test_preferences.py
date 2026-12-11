"""Preferences: unit switching keeps physical sizes, page ranges, print setup."""

from __future__ import annotations

import pytest

pytest.importorskip("gi")

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from trim import settings as preferences
from trim.geometry import CUSTOM_PAPER, ScaleMode, Unit, inch, mm
from trim.printing import sheet_page_setup
from trim.window import parse_pages


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    built = preferences.load()
    for key in built.props.settings_schema.list_keys():
        built.reset(key)
    return built


def test_switching_units_keeps_the_physical_mark_length(settings) -> None:
    settings.set_double("mark-length", 5.0)  # stored in millimetres
    for unit in Unit:
        settings.set_string("unit", unit.value)
        options = preferences.layout_options(settings, mm(210), mm(297))
        assert options.marks.length == pytest.approx(mm(5), abs=1e-12)
        assert options.unit is unit


def test_mark_settings_reach_the_geometry(settings) -> None:
    settings.set_boolean("marks-enabled", True)
    settings.set_double("mark-offset", 3.0)
    settings.set_double("mark-thickness", 0.4)
    settings.set_boolean("marks-dashed", True)
    settings.set_boolean("marks-full-length", True)
    settings.set_string("mark-color", "#ff0000")
    settings.set_double("bleed", 2.5)
    options = preferences.layout_options(settings, mm(210), mm(297))
    assert options.marks.offset == pytest.approx(mm(3), abs=1e-12)
    assert options.marks.thickness == pytest.approx(0.4)
    assert options.marks.dashed and options.marks.full_length
    assert options.marks.color == pytest.approx((1.0, 0.0, 0.0))
    assert options.bleed == pytest.approx(mm(2.5), abs=1e-12)


def test_default_paper_is_letter_and_unit_is_inches(settings) -> None:
    assert settings.get_string("paper-preset") == "letter"
    assert settings.get_string("unit") == "in"
    sheet = preferences.paper(settings)
    assert (sheet.width, sheet.height) == pytest.approx((inch(8.5), inch(11)))
    settings.set_string("paper-preset", "tabloid")
    sheet = preferences.paper(settings)
    assert sheet.width == pytest.approx(792.0)
    assert sheet.height == pytest.approx(1224.0)


def test_landscape_swaps_the_sheet_without_changing_its_size(settings) -> None:
    settings.set_string("paper-preset", "tabloid")
    portrait = preferences.paper(settings)
    settings.set_boolean("paper-landscape", True)
    landscape = preferences.paper(settings)
    assert (landscape.width, landscape.height) == (portrait.height, portrait.width)


def test_custom_paper_uses_the_stored_millimetres(settings) -> None:
    settings.set_string("paper-preset", CUSTOM_PAPER)
    settings.set_double("custom-paper-width", 300.0)
    settings.set_double("custom-paper-height", 400.0)
    sheet = preferences.paper(settings)
    assert sheet.width == pytest.approx(mm(300), abs=1e-12)
    assert sheet.height == pytest.approx(mm(400), abs=1e-12)


def test_finish_size_falls_back_to_the_source_page(settings) -> None:
    settings.set_double("finish-width", 0.0)
    settings.set_double("finish-height", 0.0)
    options = preferences.layout_options(settings, 400.0, 200.0)
    assert (options.finish_width, options.finish_height) == (400.0, 200.0)
    assert options.scale_mode is ScaleMode.ACTUAL


def test_color_helpers_round_trip() -> None:
    assert preferences.parse_color("#e01b24") == pytest.approx(
        (0xE0 / 255, 0x1B / 255, 0x24 / 255)
    )
    assert preferences.color_hex(preferences.parse_color("#123456")) == "#123456"
    assert preferences.parse_color("nonsense") == (0.0, 0.0, 0.0)


def test_print_setup_matches_the_sheet_without_margins() -> None:
    from trim.geometry import LayoutOptions, compute_layout

    layout = compute_layout(
        mm(210),
        mm(297),
        LayoutOptions(paper_width=792.0, paper_height=1224.0, finish_width=mm(210), finish_height=mm(297)),
    )
    setup = sheet_page_setup(layout)
    assert setup.get_paper_width(Gtk.Unit.POINTS) == pytest.approx(792.0, abs=1e-6)
    assert setup.get_paper_height(Gtk.Unit.POINTS) == pytest.approx(1224.0, abs=1e-6)
    assert setup.get_top_margin(Gtk.Unit.POINTS) == 0
    assert setup.get_left_margin(Gtk.Unit.POINTS) == 0


def test_page_range_parsing() -> None:
    assert parse_pages("", 5) == []
    assert parse_pages("2", 5) == [1]
    assert parse_pages("1-3", 5) == [0, 1, 2]
    assert parse_pages("1,3,5", 5) == [0, 2, 4]
    assert parse_pages("3-", 5) == [2, 3, 4]
    assert parse_pages("1-99", 5) == [0, 1, 2, 3, 4]
    assert parse_pages("0,9", 5) == []
    assert parse_pages("junk", 5) == []
    assert parse_pages(" 2 , 4 ", 5) == [1, 3]
