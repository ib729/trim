"""Application lifecycle and actions."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk

from . import APP_ID, VERSION


class TrimApplication(Adw.Application):
    """The Adw.Application behind Trim."""

    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self._window = None

    def do_startup(self) -> None:  # noqa: N802 - GObject override
        Adw.Application.do_startup(self)
        for action, accelerators in (
            ("open", ["<Control>o"]),
            ("export", ["<Control><Shift>s"]),
            ("print", ["<Control>p"]),
            ("zoom-in", ["<Control>plus", "<Control>equal"]),
            ("zoom-out", ["<Control>minus"]),
            ("zoom-fit", ["<Control>0"]),
            ("next-page", ["<Control>Page_Down"]),
            ("previous-page", ["<Control>Page_Up"]),
            ("toggle-sidebar", ["F9"]),
            ("about", []),
        ):
            if action == "about":
                self._add_about()
                continue
            self.set_accels_for_action(f"win.{action}", accelerators)

    def _add_about(self) -> None:
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._show_about)
        self.add_action(about)

    def _show_about(self, action: Gio.SimpleAction, parameter: object) -> None:
        dialog = Adw.AboutDialog(
            application_name="Trim",
            application_icon=APP_ID,
            developer_name="Ivan Belousov",
            developers=["Ivan Belousov"],
            version=VERSION,
            license_type=Gtk.License.MIT_X11,
            comments="Place documents and images on a larger sheet and add precise crop marks.",
        )
        dialog.present(self._window)

    def do_activate(self) -> None:  # noqa: N802
        window = self._get_window()
        window.present()
        window.finish_startup()

    def do_open(self, files, n_files: int, hint: str) -> None:  # noqa: N802
        # Activate first: without an active application nothing holds the main
        # loop once do_open returns, and opening a file from the shell would
        # flash a window and quit.
        self.activate()
        paths = [file.get_path() for file in files if file.get_path()]
        if paths:
            self._get_window().load_path(paths[0])

    def _get_window(self):
        from .window import TrimWindow

        if self._window is None:
            self._window = TrimWindow(self)
        return self._window
