"""Launching the application with a document from the shell keeps it running.

Opening a file skips do_activate, so this covers the whole start-up path that a
desktop entry or a double-clicked file takes.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("gi")

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("no display available", allow_module_level=True)

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib

#: How long the main loop is given before this test ends it.
RUN_TIME = 0.6


def _quit(application: object) -> bool:
    application.quit()
    return GLib.SOURCE_REMOVE


def test_launching_with_a_document_stays_open(a4_pdf: Path) -> None:
    from trim.application import TrimApplication

    application = TrimApplication()
    GLib.timeout_add(int(RUN_TIME * 1000), _quit, application)

    started = time.monotonic()
    code = application.run(["trim", str(a4_pdf)])
    elapsed = time.monotonic() - started

    assert code == 0
    # A loop that ends before our timer means the application had nothing left
    # to keep it alive, which is how a launch that never activates looks.
    assert elapsed >= RUN_TIME, "the main loop ended before the quit timer fired"
    assert application.get_windows()
    assert application._window.get_visible()
    assert application._window._document is not None
