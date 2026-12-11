"""Print the composed PDF at actual size through the GTK print dialog."""

from __future__ import annotations

import os
import tempfile

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Poppler", "0.18")
from gi.repository import Gtk, Poppler

from .geometry import Layout


def sheet_page_setup(layout: Layout) -> Gtk.PageSetup:
    """A page setup that matches the sheet exactly, without margins."""
    setup = Gtk.PageSetup()
    paper = Gtk.PaperSize.new_custom(
        "trim-sheet",
        "Trim sheet",
        layout.paper.width,
        layout.paper.height,
        Gtk.Unit.POINTS,
    )
    setup.set_paper_size(paper)
    for setter in (
        setup.set_top_margin,
        setup.set_bottom_margin,
        setup.set_left_margin,
        setup.set_right_margin,
    ):
        setter(0.0, Gtk.Unit.POINTS)
    return setup


def sheet_operation(path: str, layout: Layout) -> Gtk.PrintOperation:
    """A print operation that draws the PDF at its exact size on the sheet.

    No scaling is applied: the drawable area is the whole sheet in points, so
    what leaves the printer is the geometry the crop marks promise.
    """
    document = Poppler.Document.new_from_file(f"file://{path}", None)
    operation = Gtk.PrintOperation()
    operation.set_job_name("Trim")
    operation.set_unit(Gtk.Unit.POINTS)
    operation.set_use_full_page(True)
    operation.set_embed_page_setup(True)
    operation.set_show_progress(False)
    operation.set_default_page_setup(sheet_page_setup(layout))
    print_settings = Gtk.PrintSettings()
    print_settings.set_scale(100.0)
    operation.set_print_settings(print_settings)
    operation.set_n_pages(document.get_n_pages())

    def draw_page(operation_: Gtk.PrintOperation, context, page_number: int) -> None:
        context.save()
        document.get_page(page_number).render(context)
        context.restore()

    # The connection keeps the closure, and with it the Poppler document, alive.
    operation.connect("draw-page", draw_page)
    return operation


def print_pdf(parent: Gtk.Window, pdf: bytes, layout: Layout) -> Gtk.PrintOperationResult:
    """Show the native print dialog and print `pdf` page for page."""
    handle, path = tempfile.mkstemp(suffix=".pdf", prefix="trim-print-")
    with os.fdopen(handle, "wb") as file:
        file.write(pdf)
    try:
        return sheet_operation(path, layout).run(Gtk.PrintOperationAction.PRINT, parent)
    finally:
        os.unlink(path)
