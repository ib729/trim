"""Bridge between GSettings and the geometry options."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from gi.repository import Gio, GLib

from . import APP_ID
from .geometry import (
    CUSTOM_PAPER,
    LayoutOptions,
    MarkOptions,
    Paper,
    ScaleMode,
    Unit,
    mm,
    paper_for,
)

#: Where a checkout keeps the schema before the app is installed system-wide.
_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "data"


def load() -> Gio.Settings:
    """Return the app settings, compiling the bundled schema for uninstalled runs."""
    schema = Gio.SettingsSchemaSource.get_default().lookup(APP_ID, True)
    if schema is None:
        schema = _compile_bundled_schema()
    return Gio.Settings.new_full(schema, None, None)


def _compile_bundled_schema() -> Gio.SettingsSchema:
    source = _SCHEMA_DIR / f"{APP_ID}.gschema.xml"
    if not source.exists():
        raise RuntimeError(f"No settings schema found for {APP_ID}.")
    cache = Path(GLib.get_user_cache_dir()) / "trim" / "schemas"
    compiled = cache / "gschemas.compiled"
    if not compiled.exists() or compiled.stat().st_mtime < source.stat().st_mtime:
        compiler = shutil.which("glib-compile-schemas")
        if compiler is None:
            raise RuntimeError("glib-compile-schemas is required to load the settings schema.")
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run([compiler, "--strict", f"--targetdir={cache}", str(source.parent)], check=True)
    local = Gio.SettingsSchemaSource.new_from_directory(
        str(cache), Gio.SettingsSchemaSource.get_default(), False
    )
    schema = local.lookup(APP_ID, True)
    if schema is None:
        raise RuntimeError(f"Could not load the settings schema for {APP_ID}.")
    return schema


def unit(settings: Gio.Settings) -> Unit:
    return Unit(settings.get_string("unit"))


def paper(settings: Gio.Settings) -> Paper:
    """The selected paper, custom size included, in the chosen orientation."""
    key = settings.get_string("paper-preset")
    if key == CUSTOM_PAPER:
        preset = Paper(
            CUSTOM_PAPER,
            "Custom",
            mm(max(settings.get_double("custom-paper-width"), 1.0)),
            mm(max(settings.get_double("custom-paper-height"), 1.0)),
        )
    else:
        preset = paper_for(key)
    return preset.rotated() if settings.get_boolean("paper-landscape") else preset


def layout_options(
    settings: Gio.Settings, source_width: float, source_height: float
) -> LayoutOptions:
    """Everything the geometry engine needs, for one source page."""
    sheet = paper(settings)
    return LayoutOptions(
        paper_width=sheet.width,
        paper_height=sheet.height,
        finish_width=mm(settings.get_double("finish-width")) or source_width,
        finish_height=mm(settings.get_double("finish-height")) or source_height,
        scale_mode=ScaleMode(settings.get_string("scale-mode")),
        scale_percent=settings.get_double("scale-percent"),
        offset_x=mm(settings.get_double("offset-x")),
        offset_y=mm(settings.get_double("offset-y")),
        bleed=mm(settings.get_double("bleed")),
        unit=unit(settings),
        marks=MarkOptions(
            enabled=settings.get_boolean("marks-enabled"),
            length=mm(settings.get_double("mark-length")),
            thickness=settings.get_double("mark-thickness"),
            offset=mm(settings.get_double("mark-offset")),
            color=parse_color(settings.get_string("mark-color")),
            dashed=settings.get_boolean("marks-dashed"),
            full_length=settings.get_boolean("marks-full-length"),
        ),
    )


def parse_color(text: str) -> tuple[float, float, float]:
    """Turn "#rrggbb" into three floats, falling back to black."""
    value = text.strip().lstrip("#")
    if len(value) != 6:
        return (0.0, 0.0, 0.0)
    try:
        return (
            int(value[0:2], 16) / 255.0,
            int(value[2:4], 16) / 255.0,
            int(value[4:6], 16) / 255.0,
        )
    except ValueError:
        return (0.0, 0.0, 0.0)


def color_hex(color: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(component * 255):02x}" for component in color)
