"""The main window: document controls, live preview, export and print."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from gettext import gettext as _
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, document, processing, settings as preferences
from .geometry import (
    CUSTOM_PAPER,
    PAPERS,
    POINTS_PER_MM,
    Layout,
    LayoutOptions,
    Rect,
    ScaleMode,
    Unit,
    compute_layout,
)
from .preview import Preview
from .printing import print_pdf

UNIT_ORDER = (Unit.MILLIMETER, Unit.CENTIMETER, Unit.INCH, Unit.POINT)
UNIT_LABELS = {
    Unit.MILLIMETER: _("Millimetres"),
    Unit.CENTIMETER: _("Centimetres"),
    Unit.INCH: _("Inches"),
    Unit.POINT: _("Points"),
}
SCALE_ORDER = (ScaleMode.ACTUAL, ScaleMode.FIT, ScaleMode.CUSTOM)
SCALE_LABELS = {
    ScaleMode.ACTUAL: _("Actual size"),
    ScaleMode.FIT: _("Fit to finished size"),
    ScaleMode.CUSTOM: _("Custom scale"),
}
RANGE_ORDER = ("all", "current", "range")
RANGE_LABELS = {
    "all": _("All pages"),
    "current": _("Current page"),
    "range": _("Page range"),
}

#: Debounce before recomposing the preview, in milliseconds.
REFRESH_DELAY = 120

#: Document settings restored by "Reset to Defaults". Window and session state
#: (window size, sidebar, export directory) is deliberately left alone.
RESET_KEYS = (
    "paper-preset",
    "custom-paper-width",
    "custom-paper-height",
    "paper-landscape",
    "unit",
    "scale-mode",
    "scale-percent",
    "finish-width",
    "finish-height",
    "offset-x",
    "offset-y",
    "bleed",
    "marks-enabled",
    "mark-length",
    "mark-offset",
    "mark-thickness",
    "mark-color",
    "marks-dashed",
    "marks-full-length",
    "page-range",
    "page-range-spec",
)


def parse_pages(spec: str, count: int) -> list[int]:
    """Turn a range like "1-3,7" into zero-based page indexes."""
    pages: set[int] = set()
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        head, separator, tail = part.partition("-")
        try:
            start = int(head)
            if tail:
                end = int(tail)
            elif separator:
                end = count  # an open range such as "3-" runs to the last page
            else:
                end = start
        except ValueError:
            continue
        for page in range(max(start, 1), min(end, count) + 1):
            pages.add(page - 1)
    return sorted(pages)


class TrimWindow(Adw.ApplicationWindow):
    """The single application window."""

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(application=application, title="Trim")
        self._settings = preferences.load()
        self._document: document.Document | None = None
        self._page = 0
        self._layout: Layout | None = None
        self._options: LayoutOptions | None = None
        self._margins: tuple[float, float, float, float] | None = None
        self._pdf: bytes | None = None
        self._generation = 0
        self._load_generation = 0
        self._refresh_id = 0
        self._syncing = False
        self._writing_settings = False
        self._notes: list[str] = []
        self._issues: list[str] = []
        self._lengths: dict[str, tuple[Adw.SpinRow, bool]] = {}
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trim-work")
        self._build()
        self._settings.connect("changed", self._on_settings_changed)
        self._sync_rows()

    def _query_printable_area(self) -> None:
        """Ask the default printer how close to the paper edge it can print."""
        try:
            Gtk.enumerate_printers(self._on_printer, None, False)
        except Exception:  # printing is optional; keep going without margins
            pass

    def _on_printer(self, printer: Gtk.Printer, _data: object) -> bool:
        try:
            is_default = printer.is_default()
        except Exception:
            return False
        if not is_default:
            return False
        try:
            known, top, bottom, left, right = printer.get_hard_margins()
        except Exception:
            return True
        if known:
            self._margins = (top, bottom, left, right)
            self._schedule_refresh()
        return True

    # -- construction ----------------------------------------------------

    def _build(self) -> None:
        self.set_default_size(
            max(self._settings.get_int("window-width"), 360),
            max(self._settings.get_int("window-height"), 420),
        )
        self._toast_overlay = Adw.ToastOverlay()
        self._toolbar = Adw.ToolbarView()
        self._toast_overlay.set_child(self._toolbar)
        self.set_content(self._toast_overlay)

        self._toolbar.add_top_bar(self._build_header())

        self._split = Adw.OverlaySplitView()
        self._split.set_sidebar_position(Gtk.PackType.END)
        self._split.set_min_sidebar_width(300)
        self._split.set_max_sidebar_width(420)
        self._split.set_sidebar(self._build_sidebar())
        self._split.set_content(self._build_content())
        self._settings.bind(
            "sidebar-visible", self._split, "show-sidebar", Gio.SettingsBindFlags.DEFAULT
        )
        self._toolbar.set_content(self._split)
        self._toolbar.add_bottom_bar(self._build_bottom_bar())

        self._install_actions()
        self._install_drop()
        self.preview.connect("map", lambda *_: GLib.idle_add(self._fit_after_map))
        self.connect("close-request", self._on_close)

    def _build_header(self) -> Adw.HeaderBar:
        header = Adw.HeaderBar()

        open_button = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=_("Open a document"))
        open_button.set_action_name("win.open")
        header.pack_start(open_button)

        self._title = Adw.WindowTitle(title="Trim", subtitle=_("No document"))
        header.set_title_widget(self._title)

        sidebar_button = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text=_("Toggle the sidebar"))
        self._settings.bind(
            "sidebar-visible", sidebar_button, "active", Gio.SettingsBindFlags.DEFAULT
        )
        self._sidebar_button = sidebar_button

        menu = Gio.Menu()
        menu.append(_("Export as PDF"), "win.export")
        menu.append(_("Toggle Sidebar"), "win.toggle-sidebar")
        section = Gio.Menu()
        section.append(_("Reset to Defaults"), "win.reset")
        section.append(_("Keyboard Shortcuts"), "app.shortcuts")
        section.append(_("About Trim"), "app.about")
        menu.append_section(None, section)
        menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic", menu_model=menu, tooltip_text=_("Main Menu")
        )
        self._menu_button = menu_button

        self._print_button = Gtk.Button(icon_name="document-print-symbolic", tooltip_text=_("Print"))
        self._print_button.set_action_name("win.print")
        self._print_button.add_css_class("suggested-action")

        self._export_button = Gtk.Button(icon_name="document-save-as-symbolic", tooltip_text=_("Export as PDF"))
        self._export_button.set_action_name("win.export")

        # pack_end inserts each widget left of the previous one, so the visual
        # order right to left is menu, sidebar toggle, print, export.
        header.pack_end(menu_button)
        header.pack_end(sidebar_button)
        header.pack_end(self._print_button)
        header.pack_end(self._export_button)
        return header

    def _build_content(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._banner = Adw.Banner()
        self._banner.connect("button-clicked", self._show_issues)
        box.append(self._banner)
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.preview = Preview()
        self.preview.connect("notify::zoom", lambda *_: self._update_zoom_label())
        self.preview.connect("offset-changed", self._on_preview_offset_changed)
        self._stack.add_named(self._build_empty_state(), "empty")
        self._stack.add_named(self.preview, "preview")
        self._stack.set_visible_child_name("empty")
        box.append(self._stack)
        return box

    def _build_empty_state(self) -> Gtk.Widget:
        page = Adw.StatusPage()
        page.set_icon_name(APP_ID)
        page.set_title(_("No Document Open"))
        page.set_description(
            _("Open a PDF or an image and drop it on a larger sheet. "
              "Trim adds crop marks so you can cut it to size.")
        )
        button = Gtk.Button(label=_("Open Document"))
        button.set_action_name("win.open")
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        button.set_halign(Gtk.Align.CENTER)
        page.set_child(button)
        return page

    def _build_sidebar(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        page.add(self._build_document_group())
        page.add(self._build_paper_group())
        page.add(self._build_marks_group())
        page.add(self._build_pages_group())
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_width(True)
        scroller.set_child(page)
        return scroller

    def _build_document_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Document"))
        self._document_row = Adw.ActionRow(title=_("No document"), subtitle=_("Nothing open"))
        group.add(self._document_row)

        self._scale_row = Adw.ComboRow(
            title=_("Size"),
            model=Gtk.StringList.new([SCALE_LABELS[mode] for mode in SCALE_ORDER]),
        )
        self._scale_row.connect("notify::selected", self._on_scale_changed)
        group.add(self._scale_row)

        self._scale_percent_row = Adw.SpinRow.new_with_range(1, 1000, 1)
        self._scale_percent_row.set_title(_("Scale"))
        self._scale_percent_row.set_subtitle("%")
        self._scale_percent_row.set_digits(0)
        self._scale_percent_row.connect("notify::value", self._on_percent_changed)
        group.add(self._scale_percent_row)

        self._fit_width_row = self._length_row(_("Finished width"), "finish-width")
        self._fit_height_row = self._length_row(_("Finished height"), "finish-height")
        group.add(self._fit_width_row)
        group.add(self._fit_height_row)

        self._finished_row = Adw.ActionRow(title=_("Resulting size"))
        group.add(self._finished_row)

        self._offset_x_row = self._length_row(_("Horizontal offset"), "offset-x", lower=-1000.0)
        self._offset_y_row = self._length_row(_("Vertical offset"), "offset-y", lower=-1000.0)
        group.add(self._offset_x_row)
        group.add(self._offset_y_row)
        return group

    def _build_paper_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Paper"))
        self._paper_row = Adw.ComboRow(
            title=_("Paper size"),
            model=Gtk.StringList.new([paper.label for paper in PAPERS] + [_("Custom")]),
        )
        self._paper_row.connect("notify::selected", self._on_paper_changed)
        group.add(self._paper_row)

        self._custom_width_row = self._length_row(_("Custom width"), "custom-paper-width")
        self._custom_height_row = self._length_row(_("Custom height"), "custom-paper-height")
        group.add(self._custom_width_row)
        group.add(self._custom_height_row)

        self._orientation_row = Adw.ComboRow(
            title=_("Orientation"),
            model=Gtk.StringList.new([_("Portrait"), _("Landscape")]),
        )
        self._orientation_row.connect("notify::selected", self._on_orientation_changed)
        group.add(self._orientation_row)

        self._unit_row = Adw.ComboRow(
            title=_("Measurement units"),
            model=Gtk.StringList.new([UNIT_LABELS[unit] for unit in UNIT_ORDER]),
        )
        self._unit_row.connect("notify::selected", self._on_unit_changed)
        group.add(self._unit_row)
        return group

    def _build_marks_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Crop Marks"))
        self._marks_row = Adw.SwitchRow(title=_("Show crop marks"))
        self._settings.bind("marks-enabled", self._marks_row, "active", Gio.SettingsBindFlags.DEFAULT)
        group.add(self._marks_row)

        self._mark_length_row = self._length_row(_("Mark length"), "mark-length")
        self._mark_offset_row = self._length_row(_("Mark offset"), "mark-offset")
        self._mark_thickness_row = self._length_row(
            _("Mark thickness"), "mark-thickness", points=True, upper=10.0, step=0.05
        )
        group.add(self._mark_length_row)
        group.add(self._mark_offset_row)
        group.add(self._mark_thickness_row)

        self._color_button = Gtk.ColorDialogButton(
            dialog=Gtk.ColorDialog(title=_("Crop Mark Colour")),
            valign=Gtk.Align.CENTER,
        )
        self._color_button.connect("notify::rgba", self._on_color_changed)
        color_row = Adw.ActionRow(title=_("Mark colour"))
        color_row.add_suffix(self._color_button)
        color_row.set_activatable_widget(self._color_button)
        group.add(color_row)

        self._dashed_row = Adw.SwitchRow(title=_("Dashed cutting lines"))
        self._settings.bind("marks-dashed", self._dashed_row, "active", Gio.SettingsBindFlags.DEFAULT)
        group.add(self._dashed_row)

        self._full_row = Adw.SwitchRow(title=_("Full-length cutting lines"))
        self._settings.bind(
            "marks-full-length", self._full_row, "active", Gio.SettingsBindFlags.DEFAULT
        )
        group.add(self._full_row)

        self._bleed_row = self._length_row(_("Bleed"), "bleed")
        group.add(self._bleed_row)
        return group

    def _build_pages_group(self) -> Adw.PreferencesGroup:
        self._pages_group = Adw.PreferencesGroup(title=_("Pages"))
        self._range_row = Adw.ComboRow(
            title=_("Include"),
            model=Gtk.StringList.new([RANGE_LABELS[mode] for mode in RANGE_ORDER]),
        )
        self._range_row.connect("notify::selected", self._on_range_changed)
        self._pages_group.add(self._range_row)

        self._range_spec_row = Adw.EntryRow(title=_("Page range"))
        self._range_spec_row.connect("notify::text", self._on_range_spec_changed)
        self._pages_group.add(self._range_spec_row)
        return self._pages_group

    def _build_bottom_bar(self) -> Gtk.Widget:
        bar = Gtk.CenterBox()
        for edge in ("start", "end"):
            getattr(bar, f"set_margin_{edge}")(12)
        bar.set_margin_top(6)
        bar.set_margin_bottom(6)

        navigation = Gtk.Box(spacing=0)
        navigation.add_css_class("linked")
        previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=_("Previous page"))
        previous.set_action_name("win.previous-page")
        following = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=_("Next page"))
        following.set_action_name("win.next-page")
        navigation.append(previous)
        navigation.append(following)
        self._page_label = Gtk.Label(label="1 / 1")
        self._page_label.add_css_class("numeric")
        left = Gtk.Box(spacing=8)
        left.append(navigation)
        left.append(self._page_label)
        bar.set_start_widget(left)

        zoom = Gtk.Box(spacing=0)
        zoom.add_css_class("linked")
        zoom_out = Gtk.Button(icon_name="zoom-out-symbolic", tooltip_text=_("Zoom out"))
        zoom_out.set_action_name("win.zoom-out")
        zoom_in = Gtk.Button(icon_name="zoom-in-symbolic", tooltip_text=_("Zoom in"))
        zoom_in.set_action_name("win.zoom-in")
        fit = Gtk.Button(icon_name="zoom-fit-best-symbolic", tooltip_text=_("Fit to window"))
        fit.set_action_name("win.zoom-fit")
        zoom.append(zoom_out)
        zoom.append(zoom_in)
        zoom.append(fit)
        self._zoom_label = Gtk.Label(label="100 %")
        self._zoom_label.add_css_class("numeric")
        right = Gtk.Box(spacing=8)
        right.append(self._zoom_label)
        right.append(zoom)
        bar.set_end_widget(right)

        self._bottom_bar = bar
        bar.set_visible(False)
        return bar

    def _install_actions(self) -> None:
        group = Gio.SimpleActionGroup()

        def add(name: str, callback) -> Gio.SimpleAction:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            group.add_action(action)
            return action

        add("open", lambda *_: self._open())
        self._export_action = add("export", lambda *_: self._export())
        self._print_action = add("print", lambda *_: self._print())
        add("zoom-in", lambda *_: self._zoom_by(1.25))
        add("zoom-out", lambda *_: self._zoom_by(1 / 1.25))
        add("zoom-fit", lambda *_: self._fit())
        add("next-page", lambda *_: self._go(1))
        add("previous-page", lambda *_: self._go(-1))
        add(
            "toggle-sidebar",
            lambda *_: self._settings.set_boolean(
                "sidebar-visible", not self._settings.get_boolean("sidebar-visible")
            ),
        )
        add("reset", lambda *_: self._reset_to_defaults())
        self.insert_action_group("win", group)
        self._export_action.set_enabled(False)
        self._print_action.set_enabled(False)

    def _install_drop(self) -> None:
        target = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        target.connect("drop", self._on_drop)
        self.add_controller(target)

    def _on_drop(self, _target: Gtk.DropTarget, value: Gio.File, _x: float, _y: float) -> bool:
        path = value.get_path()
        if not path:
            return False
        self.load_path(path)
        return True

    # -- length rows -----------------------------------------------------

    def _length_row(
        self,
        title: str,
        key: str,
        *,
        points: bool = False,
        lower: float = 0.0,
        upper: float = 1000.0,
        step: float = 0.5,
    ) -> Adw.SpinRow:
        row = Adw.SpinRow.new_with_range(lower, upper, step)
        row.set_title(title)
        row.set_digits(2 if points else 1)
        self._lengths[key] = (row, points)
        row.connect("notify::value", self._on_length_changed, key)
        return row

    def _write_setting(self, writer) -> None:
        self._writing_settings = True
        try:
            writer()
        finally:
            self._writing_settings = False

    def _on_length_changed(self, row: Adw.SpinRow, _param: object, key: str) -> None:
        if self._syncing:
            return
        points = self._lengths[key][1]
        value = row.get_value()
        stored = value if points else value * preferences.unit(self._settings).points / POINTS_PER_MM
        self._write_setting(lambda: self._settings.set_double(key, stored))
        self._schedule_refresh()

    def _on_percent_changed(self, row: Adw.SpinRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(lambda: self._settings.set_double("scale-percent", row.get_value()))
        self._schedule_refresh()

    def _on_color_changed(self, button: Gtk.ColorDialogButton, _param: object) -> None:
        if self._syncing:
            return
        color = button.get_rgba()
        self._write_setting(
            lambda: self._settings.set_string(
                "mark-color", preferences.color_hex((color.red, color.green, color.blue))
            )
        )
        self._schedule_refresh()

    def _on_scale_changed(self, row: Adw.ComboRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(
            lambda: self._settings.set_string("scale-mode", SCALE_ORDER[row.get_selected()].value)
        )
        self._sync_rows()
        self._schedule_refresh()

    def _on_paper_changed(self, row: Adw.ComboRow, _param: object) -> None:
        if self._syncing:
            return
        index = row.get_selected()
        key = PAPERS[index].key if index < len(PAPERS) else CUSTOM_PAPER
        self._write_setting(lambda: self._settings.set_string("paper-preset", key))
        self._sync_rows()
        self._schedule_refresh()

    def _on_orientation_changed(self, row: Adw.ComboRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(
            lambda: self._settings.set_boolean("paper-landscape", row.get_selected() == 1)
        )
        self._sync_rows()
        self._schedule_refresh()

    def _on_unit_changed(self, row: Adw.ComboRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(
            lambda: self._settings.set_string("unit", UNIT_ORDER[row.get_selected()].value)
        )
        self._sync_rows()
        self._schedule_refresh()

    def _on_range_changed(self, row: Adw.ComboRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(
            lambda: self._settings.set_string("page-range", RANGE_ORDER[row.get_selected()])
        )
        self._sync_rows()

    def _on_range_spec_changed(self, row: Adw.EntryRow, _param: object) -> None:
        if self._syncing:
            return
        self._write_setting(lambda: self._settings.set_string("page-range-spec", row.get_text()))

    def _on_settings_changed(self, _settings: Gio.Settings, key: str) -> None:
        if key in ("window-width", "window-height", "sidebar-visible", "export-directory"):
            return
        if not self._writing_settings:
            self._sync_rows()
        if key not in ("page-range", "page-range-spec"):
            self._schedule_refresh()

    def _reset_to_defaults(self) -> None:
        def apply_reset() -> None:
            self._settings.delay()
            for key in RESET_KEYS:
                self._settings.reset(key)
            self._settings.apply()

        self._write_setting(apply_reset)
        self._sync_rows()
        self._refresh_now()
        self._toast(_("Settings reset to defaults"))

    # -- synchronisation -------------------------------------------------

    def _sync_rows(self) -> None:
        settings = self._settings
        self._syncing = True
        try:
            unit = preferences.unit(settings)
            self._unit_row.set_selected(UNIT_ORDER.index(unit))
            self._paper_row.set_selected(
                next(
                    (index for index, paper in enumerate(PAPERS)
                     if paper.key == settings.get_string("paper-preset")),
                    len(PAPERS),
                )
            )
            for key, (row, points) in self._lengths.items():
                stored = settings.get_double(key)
                if key in ("finish-width", "finish-height") and stored <= 0:
                    source = self._source_size()
                    stored = (source[0] if key == "finish-width" else source[1]) / POINTS_PER_MM
                if points:
                    row.set_value(stored)
                    row.set_subtitle("pt")
                else:
                    row.set_value(unit.from_points(stored * POINTS_PER_MM))
                    row.set_subtitle(unit.value)
                    row.set_digits(unit.digits)
                    adjustment = row.get_adjustment()
                    adjustment.set_step_increment(unit.step)
                    adjustment.set_page_increment(unit.step * 10)
            self._scale_row.set_selected(
                SCALE_ORDER.index(ScaleMode(settings.get_string("scale-mode")))
            )
            self._scale_percent_row.set_value(settings.get_double("scale-percent"))
            self._orientation_row.set_selected(
                1 if settings.get_boolean("paper-landscape") else 0
            )
            sheet = preferences.paper(settings)
            self._orientation_row.set_subtitle(
                f"{unit.format(sheet.width)} × {unit.format(sheet.height)}"
            )
            mode = settings.get_string("page-range")
            self._range_row.set_selected(RANGE_ORDER.index(mode) if mode in RANGE_ORDER else 0)
            self._range_spec_row.set_text(settings.get_string("page-range-spec"))
            self._color_button.set_rgba(
                self._rgba(preferences.parse_color(settings.get_string("mark-color")))
            )

            custom = settings.get_string("paper-preset") == CUSTOM_PAPER
            self._custom_width_row.set_visible(custom)
            self._custom_height_row.set_visible(custom)
            scale_mode = settings.get_string("scale-mode")
            self._scale_percent_row.set_visible(scale_mode == ScaleMode.CUSTOM.value)
            self._fit_width_row.set_visible(scale_mode == ScaleMode.FIT.value)
            self._fit_height_row.set_visible(scale_mode == ScaleMode.FIT.value)
            self._range_spec_row.set_visible(mode == "range")
            self._pages_group.set_visible(
                self._document is not None and self._document.page_count > 1
            )
            enabled = settings.get_boolean("marks-enabled")
            for row in (
                self._mark_length_row,
                self._mark_offset_row,
                self._mark_thickness_row,
                self._dashed_row,
                self._full_row,
                self._bleed_row,
            ):
                row.set_sensitive(enabled)
            # A full-length line lies on the trim edge, so its length and offset
            # have nothing to act on.
            full_length = settings.get_boolean("marks-full-length")
            for row in (self._mark_length_row, self._mark_offset_row):
                row.set_sensitive(enabled and not full_length)
        finally:
            self._syncing = False

    @staticmethod
    def _rgba(color: tuple[float, float, float]) -> Gdk.RGBA:
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue, rgba.alpha = (*color, 1.0)
        return rgba

    # -- document --------------------------------------------------------

    def load_path(self, path: str) -> None:
        """Open `path` off the main loop, keeping the previous document on failure.

        Parsing a long PDF takes a few hundred milliseconds, which is enough to
        stall the window, so it runs on the worker and lands back as an idle.
        """
        self._load_generation += 1
        generation = self._load_generation
        target = Path(path)
        future = self._executor.submit(document.load, target)
        future.add_done_callback(
            lambda done: GLib.idle_add(self._loaded, generation, target, done)
        )

    def _loaded(self, generation: int, path: Path, future) -> bool:
        if generation != self._load_generation:
            return False  # a newer file was opened meanwhile
        try:
            loaded = future.result()
        except Exception as error:  # an unreadable file must not kill the window
            self._show_error(_("Could not open “{name}”").format(name=path.name), str(error))
            return False
        if self._document is not None:
            self.preview.set_pdf(None)
        self._document = loaded
        self._page = 0
        self._notes = []
        if loaded.is_image and loaded.resolution is None:
            self._notes = [
                _("This image has no resolution metadata, so its size is an estimate. "
                  "Set the finished size to control the printed dimensions.")
            ]
        self._title.set_subtitle(loaded.path.name)
        self._stack.set_visible_child_name("preview")
        self._bottom_bar.set_visible(True)
        self._export_action.set_enabled(True)
        self._print_action.set_enabled(True)
        self._sync_rows()
        self._refresh_now()
        self.preview.fit()
        return False

    def finish_startup(self) -> None:
        """Called once the window is shown without a document."""
        self._refresh_now()
        self._query_printable_area()

    def _source_size(self) -> tuple[float, float]:
        if self._document is None:
            return (0.0, 0.0)
        return self._document.sizes[min(self._page, self._document.page_count - 1)]

    def _selected_pages(self) -> list[int] | None:
        if self._document is None:
            return None
        count = self._document.page_count
        mode = self._settings.get_string("page-range")
        if mode == "current":
            return [self._page]
        if mode == "range":
            return parse_pages(self._settings.get_string("page-range-spec"), count) or None
        return list(range(count))

    # -- preview ---------------------------------------------------------

    def _schedule_refresh(self) -> None:
        if self._refresh_id:
            GLib.source_remove(self._refresh_id)
        self._refresh_id = GLib.timeout_add(REFRESH_DELAY, self._refresh)

    def _refresh_now(self) -> None:
        if self._refresh_id:
            GLib.source_remove(self._refresh_id)
            self._refresh_id = 0
        self._refresh()

    def _on_preview_offset_changed(self, _preview: Preview, offset_x: float, offset_y: float) -> None:
        def write() -> None:
            self._settings.delay()
            self._settings.set_double("offset-x", offset_x / POINTS_PER_MM)
            self._settings.set_double("offset-y", offset_y / POINTS_PER_MM)
            self._settings.apply()

        self._write_setting(write)
        unit = preferences.unit(self._settings)
        self._syncing = True
        try:
            self._offset_x_row.set_value(unit.from_points(offset_x))
            self._offset_y_row.set_value(unit.from_points(offset_y))
        finally:
            self._syncing = False
        self._update_layout()
        self._schedule_refresh()

    def _update_layout(self) -> tuple[LayoutOptions, Layout] | None:
        if self._document is None:
            return None
        width, height = self._source_size()
        options = preferences.layout_options(self._settings, width, height)
        printable = None
        if self._margins is not None:
            top, bottom, left, right = self._margins
            printable_width = options.paper_width - left - right
            printable_height = options.paper_height - top - bottom
            if printable_width > 0 and printable_height > 0:
                printable = Rect(left, bottom, printable_width, printable_height)
        layout = compute_layout(width, height, options, printable)
        self._options = options
        self._layout = layout
        self.preview.set_layout(layout)
        self.preview.set_printable(printable)
        self._update_summary(layout)
        self._update_issues(layout)
        return options, layout

    def _refresh(self) -> bool:
        self._refresh_id = 0
        if self._document is None:
            self._stack.set_visible_child_name("empty")
            self._bottom_bar.set_visible(False)
            return False

        result = self._update_layout()
        if result is None:
            return False
        options, layout = result

        self._generation += 1
        generation = self._generation
        page = self._page
        data = self._document.data
        future = self._executor.submit(processing.compose_pdf, data, [page], options)
        future.add_done_callback(lambda done: GLib.idle_add(self._composed, generation, layout, done))
        return False

    def _composed(self, generation: int, layout: Layout, future) -> bool:
        if generation != self._generation:
            return False
        try:
            pdf = future.result()
        except Exception as error:  # a broken page must not kill the window
            self._show_error(_("Could not build the preview"), str(error))
            return False
        self._pdf = pdf
        self.preview.set_pdf(pdf, layout)
        return False

    def _update_summary(self, layout: Layout) -> None:
        unit = layout.unit
        if self._document is not None:
            count = self._document.page_count
            source = _("{count} pages · {width} × {height}").format(
                count=count,
                width=unit.format(layout.source_width),
                height=unit.format(layout.source_height),
            )
            self._document_row.set_title(self._document.path.name)
            self._document_row.set_subtitle(
                source if count > 1 else unit.format(layout.source_width)
                + " × "
                + unit.format(layout.source_height)
            )
            self._page_label.set_text(f"{self._page + 1} / {count}")
        self._finished_row.set_subtitle(
            "{size} · {percent} %".format(
                size=f"{unit.format(layout.content.width)} × {unit.format(layout.content.height)}",
                percent=f"{layout.scale * 100:.0f}",
            )
        )

    def _update_issues(self, layout: Layout) -> None:
        self._issues = list(self._notes) + [issue.message for issue in layout.issues]
        if not self._issues:
            self._banner.set_revealed(False)
            return
        if len(self._issues) == 1:
            self._banner.set_title(self._issues[0])
            self._banner.set_button_label("")
        else:
            self._banner.set_title(
                _("{count} layout warnings").format(count=len(self._issues))
            )
            self._banner.set_button_label(_("Details"))
        self._banner.set_revealed(True)

    def _show_issues(self, *_args: object) -> None:
        dialog = Adw.AlertDialog(heading=_("Layout Warnings"), body="\n\n".join(self._issues))
        dialog.add_response("close", _("Close"))
        dialog.set_default_response("close")
        dialog.set_close_response("close")
        dialog.present(self)

    def _fit_after_map(self) -> bool:
        self._fit()
        return False

    def _fit(self) -> None:
        self.preview.fit()

    def _zoom_by(self, factor: float) -> None:
        self.preview.set_zoom(self.preview.zoom * factor)

    def _update_zoom_label(self) -> None:
        self._zoom_label.set_text(f"{round(self.preview.zoom * 100)} %")

    def _go(self, step: int) -> None:
        if self._document is None:
            return
        page = self._page + step
        if 0 <= page < self._document.page_count:
            self._page = page
            self._refresh_now()

    # -- open, export, print ---------------------------------------------

    def _open(self) -> None:
        dialog = Gtk.FileDialog(title=_("Open Document"))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        documents = Gtk.FileFilter(name=_("Documents and Images"))
        for mime in ("application/pdf", "image/png", "image/jpeg", "image/tiff", "image/webp"):
            documents.add_mime_type(mime)
        pdf = Gtk.FileFilter(name=_("PDF Documents"))
        pdf.add_mime_type("application/pdf")
        filters.append(documents)
        filters.append(pdf)
        dialog.set_filters(filters)
        dialog.set_default_filter(documents)
        dialog.open(self, None, self._open_finished)

    def _open_finished(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        path = file.get_path()
        if path:
            self.load_path(path)

    def _export(self) -> None:
        if self._document is None:
            return
        if not self._selected_pages():
            self._toast(_("The page range does not contain any page."))
            return
        if self._layout is not None and self._layout.issues:
            dialog = Adw.AlertDialog(
                heading=_("Export Anyway?"),
                body="\n\n".join(issue.message for issue in self._layout.issues),
            )
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("export", _("Export"))
            dialog.set_response_appearance("export", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            dialog.choose(self, None, self._export_confirmed)
            return
        self._choose_export_file()

    def _export_confirmed(self, dialog: Adw.AlertDialog, result) -> None:
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return
        if response == "export":
            self._choose_export_file()

    def _choose_export_file(self) -> None:
        if self._document is None:
            return
        dialog = Gtk.FileDialog(title=_("Export PDF"))
        dialog.set_initial_name(self._document.path.with_suffix(".pdf").name)
        folder = self._settings.get_string("export-directory")
        if folder:
            dialog.set_initial_folder(Gio.File.new_for_path(folder))
        pdf_filter = Gtk.FileFilter(name=_("PDF Document"))
        pdf_filter.add_mime_type("application/pdf")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(pdf_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(pdf_filter)
        dialog.save(self, None, self._export_finished)

    def _export_finished(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return
        path = file.get_path()
        pages = self._selected_pages()
        options = self._options
        if not path or not pages or options is None or self._document is None:
            return
        target = Path(path)
        if target.suffix.lower() != ".pdf":
            target = target.with_suffix(".pdf")
        self._settings.set_string("export-directory", str(target.parent))
        future = self._executor.submit(
            processing.compose_pdf, self._document.data, pages, options
        )
        future.add_done_callback(lambda done: GLib.idle_add(self._export_done, target, done))

    def _export_done(self, target: Path, future) -> bool:
        try:
            pdf = future.result()
        except Exception as error:
            self._show_error(_("Export failed"), str(error))
            return False
        try:
            target.write_bytes(pdf)
        except OSError as error:
            self._show_error(
                _("Could not save “{name}”").format(name=target.name), str(error)
            )
            return False
        self._toast(_("Exported “{name}”").format(name=target.name))
        return False

    def _print(self) -> None:
        if self._document is None or self._layout is None:
            return
        if not self._selected_pages():
            self._toast(_("The page range does not contain any page."))
            return
        unit = self._layout.unit
        dialog = Adw.AlertDialog(
            heading=_("Print at Actual Size"),
            body=_(
                "Trim placed the document at its exact size on {width} × {height} paper. "
                "In the print dialog, keep that paper size and make sure scaling is set to "
                "100% or “actual size”, otherwise the printed size will not match the crop marks."
            ).format(
                width=unit.format(self._layout.paper.width),
                height=unit.format(self._layout.paper.height),
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("print", _("Print"))
        dialog.set_response_appearance("print", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("print")
        dialog.set_close_response("cancel")
        dialog.choose(self, None, self._print_confirmed)

    def _print_confirmed(self, dialog: Adw.AlertDialog, result) -> None:
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return
        pages = self._selected_pages()
        options = self._options
        if response != "print" or not pages or options is None or self._document is None:
            return
        future = self._executor.submit(
            processing.compose_pdf, self._document.data, pages, options
        )
        future.add_done_callback(lambda done: GLib.idle_add(self._print_ready, done))

    def _print_ready(self, future) -> bool:
        try:
            pdf = future.result()
        except Exception as error:
            self._show_error(_("Could not prepare the print job"), str(error))
            return False
        if self._layout is None:
            return False
        try:
            result = print_pdf(self, pdf, self._layout)
        except Exception as error:
            self._show_error(_("Printing failed"), str(error))
            return False
        if result == Gtk.PrintOperationResult.ERROR:
            self._show_error(_("Printing failed"), _("The printer did not accept the job."))
        return False

    # -- dialogs and lifetime --------------------------------------------

    def _show_error(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("close", _("Close"))
        dialog.set_default_response("close")
        dialog.set_close_response("close")
        dialog.present(self)

    def _toast(self, message: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=message, timeout=3))

    def _on_close(self, *_args: object) -> bool:
        if not self.is_maximized():
            self._settings.set_int("window-width", self.get_width())
            self._settings.set_int("window-height", self.get_height())
        self.preview.shutdown()
        self._executor.shutdown(wait=False)
        return False
