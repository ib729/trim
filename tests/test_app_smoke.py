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


def test_preview_renders_the_composed_sheet(window, a4_pdf: Path) -> None:
    from trim.preview import render_page

    window.load_path(str(a4_pdf))
    assert pump(lambda: window._pdf is not None)
    surface = render_page(window._pdf, 1.0, 1.0)
    assert surface.get_width() == pytest.approx(792, abs=1)
    assert surface.get_height() == pytest.approx(1224, abs=1)
