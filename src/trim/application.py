"""Application lifecycle and actions."""

from __future__ import annotations

from gettext import gettext as _

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio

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
            # ? needs Shift on most layouts and GTK matches the modifiers as
            # pressed, so register the spelling with Shift as well.
            ("shortcuts", ["<Control>question", "<Control><Shift>question"]),
            ("about", []),
        ):
            if action == "about":
                self._add_action("about", self._show_about)
                continue
            if action == "shortcuts":
                self._add_action("shortcuts", self._show_shortcuts)
                self.set_accels_for_action("app.shortcuts", accelerators)
                continue
            self.set_accels_for_action(f"win.{action}", accelerators)

    def _add_action(self, name: str, callback) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)

    def _show_shortcuts(self, _action: Gio.SimpleAction, _parameter: object) -> None:
        dialog = Adw.ShortcutsDialog()
        for title, items in (
            (
                _("Document"),
                (
                    (_("Open Document"), "win.open"),
                    (_("Export as PDF"), "win.export"),
                    (_("Print"), "win.print"),
                    (_("Previous Page"), "win.previous-page"),
                    (_("Next Page"), "win.next-page"),
                ),
            ),
            (
                _("View"),
                (
                    (_("Zoom In"), "win.zoom-in"),
                    (_("Zoom Out"), "win.zoom-out"),
                    (_("Fit to Window"), "win.zoom-fit"),
                    (_("Toggle Sidebar"), "win.toggle-sidebar"),
                ),
            ),
            (
                _("General"),
                ((_("Keyboard Shortcuts"), "app.shortcuts"),),
            ),
        ):
            section = Adw.ShortcutsSection(title=title)
            for label, action_name in items:
                section.add(Adw.ShortcutsItem.new_from_action(label, action_name))
            dialog.add(section)
        dialog.present(self._window)

    def _show_about(self, action: Gio.SimpleAction, parameter: object) -> None:
        dialog = Adw.AboutDialog(
            application_name="Trim",
            application_icon=APP_ID,
            developer_name="Ivan Belousov",
            version=VERSION,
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
