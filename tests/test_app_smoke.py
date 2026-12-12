"""Smoke test: the real window loads a document and composes the sheet.

Skipped without a display; run it under ``xvfb-run -a pytest`` in CI.
"""

from __future__ import annotations

import os
import time
from itertools import count
from pathlib import Path

import pytest

pytest.importorskip("gi")

_WINDOWS = count()

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("no display available", allow_module_level=True)

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from trim import APP_ID
from trim.geometry import mm


def pump(condition, timeout: float = 15.0) -> bool:
    """Run the main loop until `condition` is true or the timeout expires."""
    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@pytest.fixture
def window():
    from gi.repository import Gio

    # A fresh id per window: an exported application stays on the bus for the
    # life of the process.
    application = Adw.Application(
        application_id=f"{APP_ID}.test{next(_WINDOWS)}",
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    try:
        application.register(None)
    except GLib.Error as error:  # another instance owns the name
        pytest.skip(f"cannot register the application: {error.message}")
    from trim.window import TrimWindow

    built = TrimWindow(application)
    yield built
    built.destroy()


def test_window_composes_the_acceptance_layout(window, a4_pdf: Path) -> None:
    from pypdf import PdfReader
    import io

    window._settings.set_string("paper-preset", "tabloid")
    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None), "the preview never composed"

    layout = window._layout
    assert layout is not None
    assert layout.content.width == pytest.approx(mm(210), abs=1e-9)
    assert layout.content.height == pytest.approx(mm(297), abs=1e-9)

    reader = PdfReader(io.BytesIO(window._pdf))
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(792.0, abs=0)
    assert float(box.height) == pytest.approx(1224.0, abs=0)
    assert "Trim acceptance page" in reader.pages[0].extract_text()


def test_window_reports_a_bad_file(window, tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    window.load_path(str(broken))
    assert window._document is None


def test_app_id_is_the_settings_schema_id() -> None:
    assert Gtk is not None and Adw is not None
    from trim.settings import load

    settings = load()
    assert settings.props.settings_schema.get_id() == APP_ID


def test_unit_switch_in_the_sidebar_keeps_the_physical_size(window) -> None:
    settings = window._settings
    settings.set_double("mark-length", 5.0)  # millimetres
    settings.set_string("unit", "in")
    row = window._mark_length_row
    assert row.get_value() == pytest.approx(5.0 / 25.4, abs=1e-9)
    row.set_value(1.0)  # one inch
    assert settings.get_double("mark-length") == pytest.approx(25.4, abs=1e-9)


def test_preview_draws_the_composed_sheet(window, a4_pdf: Path) -> None:
    from trim.preview import render_page

    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)
    surface = render_page(window._pdf, 1.0)
    assert surface.get_width() == pytest.approx(792, abs=1)
    assert surface.get_height() == pytest.approx(1224, abs=1)


def test_preview_guides_are_drawn(window, a4_pdf: Path) -> None:
    import cairo

    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)

    width, height = 900, 1300
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    context = cairo.Context(surface)
    window.preview._draw(window.preview._area, context, width, height)
    data = bytes(surface.get_data())
    stride = surface.get_stride()

    def pixel(x: int, y: int) -> tuple[int, int, int, int]:
        offset = y * stride + x * 4
        blue, green, red, alpha = data[offset : offset + 4]
        return red, green, blue, alpha

    zoom = window.preview.zoom
    layout = window._layout
    left = max(28, (width - layout.paper.width * zoom) / 2)
    top = max(28, (height - layout.paper.height * zoom) / 2)

    # The sheet itself is painted white.
    assert pixel(int(left + 300), int(top + 300)) == (255, 255, 255, 255)
    # The trim outline is the accent blue, so blue wins over red.
    trim_x = int(left + layout.content.left * zoom)
    trim_y = int(top + (layout.paper.height - layout.content.top) * zoom + 200)
    red, green, blue, _alpha = pixel(trim_x, trim_y)
    assert blue > red


def test_a_too_small_sheet_shows_a_warning(window, a4_pdf: Path) -> None:
    window._settings.set_string("paper-preset", "a5")
    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)
    assert window._banner.get_revealed()
    assert any("larger than the paper" in issue for issue in window._issues)


def test_window_paints_itself(window, a4_pdf: Path) -> None:
    window._settings.set_string("paper-preset", "tabloid")
    window.set_default_size(1180, 780)
    window.present()
    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)
    pump(lambda: False, timeout=0.2)  # let the frame be drawn

    paintable = Gtk.WidgetPaintable.new(window)
    snapshot = Gtk.Snapshot()
    paintable.snapshot(snapshot, 1180, 780)
    node = snapshot.to_node()
    assert node is not None, "the window produced an empty render node"


def test_print_export_draws_the_sheet_at_actual_size(a4_pdf: Path, tmp_path: Path) -> None:
    """The print operation, run against GTK's PDF backend, keeps the geometry."""
    from pypdf import PdfReader

    from trim.geometry import LayoutOptions, ScaleMode, inch, mm
    from trim.printing import sheet_operation
    from trim.processing import compose_pdf

    options = LayoutOptions(
        paper_width=inch(11),
        paper_height=inch(17),
        finish_width=mm(210),
        finish_height=mm(297),
        scale_mode=ScaleMode.ACTUAL,
    )
    composed = tmp_path / "composed.pdf"
    composed.write_bytes(compose_pdf(a4_pdf.read_bytes(), [0], options))
    printed = tmp_path / "printed.pdf"

    operation = sheet_operation(str(composed), window_layout(options))
    operation.set_export_filename(str(printed))
    operation.run(Gtk.PrintOperationAction.EXPORT, None)

    assert printed.is_file(), "the print backend produced no file"
    reader = PdfReader(str(printed))
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(792.0, abs=0.5)
    assert float(box.height) == pytest.approx(1224.0, abs=0.5)
    # GTK's print backend rasterises what Poppler hands it, so the page carries
    # an image of the sheet rather than the original text objects.
    assert reader.pages[0].get_contents().get_data().strip()


def window_layout(options):
    from trim.geometry import compute_layout, mm

    return compute_layout(mm(210), mm(297), options)


def test_header_packs_the_menu_after_the_sidebar_toggle(window) -> None:
    window.set_default_size(1180, 780)
    window.present()
    pump(lambda: False, timeout=0.3)
    sidebar_ok, sidebar = window._sidebar_button.compute_bounds(window)
    menu_ok, menu = window._menu_button.compute_bounds(window)
    assert sidebar_ok and menu_ok
    assert menu.get_x() > sidebar.get_x(), "the main menu must sit right of the sidebar toggle"


def test_the_app_icons_are_scalable_svgs() -> None:
    import xml.etree.ElementTree as ElementTree
    from pathlib import Path

    icons = Path(__file__).resolve().parents[1] / "data" / "icons" / "hicolor"
    for path in (
        icons / "scalable" / "apps" / "com.ivanbelousov.trim.svg",
        icons / "symbolic" / "apps" / "com.ivanbelousov.trim-symbolic.svg",
    ):
        root = ElementTree.parse(path).getroot()
        assert root.get("viewBox") is not None
        assert not root.findall(".//{http://www.w3.org/2000/svg}text")


def test_reset_restores_document_defaults_and_spares_session_state(window) -> None:
    settings = window._settings
    settings.set_string("paper-preset", "tabloid")
    settings.set_string("unit", "mm")
    settings.set_double("mark-length", 12.0)
    settings.set_string("mark-color", "#ff0000")
    settings.set_string("scale-mode", "custom")
    settings.set_double("scale-percent", 250.0)
    settings.set_boolean("sidebar-visible", False)
    settings.set_string("export-directory", "/tmp")

    window._reset_to_defaults()

    assert settings.get_string("paper-preset") == "letter"
    assert settings.get_string("unit") == "in"
    assert settings.get_double("mark-length") == 5.0
    assert settings.get_string("mark-color") == "#000000"
    assert settings.get_string("scale-mode") == "actual"
    assert settings.get_double("scale-percent") == 100.0
    # Window and session state is not document settings.
    assert settings.get_boolean("sidebar-visible") is False
    assert settings.get_string("export-directory") == "/tmp"


def test_wheel_zoom_moves_one_step_per_notch() -> None:
    from trim.preview import ZOOM_STEP, wheel_zoom_factor

    assert wheel_zoom_factor(-1.0) == pytest.approx(ZOOM_STEP)
    assert wheel_zoom_factor(1.0) == pytest.approx(1 / ZOOM_STEP)
    # A trackpad flick arrives in fractions of a notch, a flung wheel in large ones.
    assert wheel_zoom_factor(-0.5) == pytest.approx(ZOOM_STEP**0.5)
    assert wheel_zoom_factor(-50.0) == pytest.approx(ZOOM_STEP**3)


def test_ctrl_scroll_zooms_and_plain_scroll_does_not(window) -> None:
    from gi.repository import Gdk, Gtk

    from trim.preview import ZOOM_STEP

    preview = window.preview
    preview.set_zoom(1.0)

    model = preview.observe_controllers()
    controllers = [model.get_item(index) for index in range(model.get_n_items())]
    assert any(isinstance(one, Gtk.EventControllerScroll) for one in controllers)
    assert any(isinstance(one, Gtk.GestureZoom) for one in controllers)

    assert preview.scroll_zoom(Gdk.ModifierType(0), -1.0) is False
    assert preview.zoom == pytest.approx(1.0), "a plain wheel must still scroll"

    assert preview.scroll_zoom(Gdk.ModifierType.CONTROL_MASK, -1.0) is True
    assert preview.zoom == pytest.approx(ZOOM_STEP)
    assert preview.scroll_zoom(Gdk.ModifierType.CONTROL_MASK, 1.0) is True
    assert preview.zoom == pytest.approx(1.0)


def test_pinch_zooms_around_the_gesture_start(window) -> None:
    class FakeGesture:
        def __init__(self, scale: float) -> None:
            self.scale = scale

        def get_scale_delta(self) -> float:
            return self.scale

    preview = window.preview
    controllers = [
        preview.observe_controllers().get_item(i)
        for i in range(preview.observe_controllers().get_n_items())
    ]
    zoom_gesture = next(c for c in controllers if isinstance(c, Gtk.GestureZoom))
    assert zoom_gesture.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE

    preview.set_zoom(1.0)
    preview._on_pinch_begin(None)
    preview._on_pinch_scale(FakeGesture(1.5))
    assert preview.zoom == pytest.approx(1.5)
    preview._on_pinch_scale(FakeGesture(2.0))
    assert preview.zoom == pytest.approx(2.0), "the gesture scale is cumulative"
    preview._on_pinch_end(None)
    preview._on_pinch_scale(FakeGesture(2.0))
    assert preview.zoom == pytest.approx(2.0), "a finished gesture must not zoom again"


def test_zoom_stays_within_limits_and_reaches_the_label(window) -> None:
    from trim.preview import MAX_ZOOM, MIN_ZOOM

    preview = window.preview
    preview.set_zoom(2.0)
    assert window._zoom_label.get_text() == "200 %"

    preview.set_zoom(1e6)
    assert preview.zoom == pytest.approx(MAX_ZOOM)
    preview.set_zoom(-1.0)
    assert preview.zoom == pytest.approx(MIN_ZOOM)


def test_full_length_lines_disable_the_rows_that_cannot_act(window) -> None:
    settings = window._settings
    settings.set_boolean("marks-enabled", True)
    settings.set_boolean("marks-full-length", True)
    window._sync_rows()

    assert window._mark_length_row.get_sensitive() is False
    assert window._mark_offset_row.get_sensitive() is False
    assert window._mark_thickness_row.get_sensitive() is True

    settings.set_boolean("marks-full-length", False)
    window._sync_rows()
    assert window._mark_length_row.get_sensitive() is True
    assert window._mark_offset_row.get_sensitive() is True


def test_size_row_has_no_subtitle(window) -> None:
    assert not window._scale_row.get_subtitle()


def test_length_row_steps_follow_unit(window) -> None:
    for unit, expected in (("in", 0.05), ("cm", 0.1), ("mm", 1.0), ("pt", 1.0)):
        window._settings.set_string("unit", unit)
        assert window._offset_x_row.get_adjustment().get_step_increment() == pytest.approx(expected)
        assert window._mark_thickness_row.get_adjustment().get_step_increment() == pytest.approx(0.05)


def test_canvas_drag_updates_offsets_and_snaps_to_center(window, a4_pdf: Path) -> None:
    window._settings.set_double("offset-x", 0.0)
    window._settings.set_double("offset-y", 0.0)
    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)

    window.preview.set_zoom(1.0)
    window.preview._on_drag_begin(None, 0.0, 0.0)
    window.preview._on_drag_update(None, 20.0, -30.0)
    assert window._settings.get_double("offset-x") == pytest.approx(20.0 / (72.0 / 25.4), abs=1e-6)
    assert window._settings.get_double("offset-y") == pytest.approx(30.0 / (72.0 / 25.4), abs=1e-6)
    # Near center, both axes snap to 0.
    window.preview._on_drag_update(None, 3.0, -2.0)
    assert window._settings.get_double("offset-x") == 0.0
    assert window._settings.get_double("offset-y") == 0.0
    window.preview._on_drag_end(None, 3.0, -2.0)


def test_shortcuts_action_is_registered_with_accel() -> None:
    from gi.repository import Gio
    from trim.application import TrimApplication

    app = TrimApplication()
    app.set_application_id(f"{APP_ID}.test{next(_WINDOWS)}")
    app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    app.activate()
    try:
        assert app.lookup_action("shortcuts") is not None
        # ? needs Shift on most layouts, so both spellings are bound.
        assert app.get_accels_for_action("app.shortcuts") == [
            "<Control>question",
            "<Shift><Control>question",
        ]
        app.activate_action("shortcuts", None)
    finally:
        if app._window is not None:
            app._window.destroy()
