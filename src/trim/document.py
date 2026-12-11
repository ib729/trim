"""Load a PDF or an image into PDF bytes the rest of the app can place."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from . import images
from .processing import page_sizes

#: Resolution assumed for images that carry no usable physical resolution.
FALLBACK_DPI = 96.0


class DocumentError(Exception):
    """A file that Trim cannot open, with a message meant for the user."""


@dataclass(frozen=True)
class Document:
    """A loaded source: PDF bytes, page sizes in points and image metadata."""

    path: Path
    data: bytes
    sizes: tuple[tuple[float, float], ...]
    resolution: tuple[float, float] | None = None

    @property
    def page_count(self) -> int:
        return len(self.sizes)

    @property
    def is_image(self) -> bool:
        return self.path.suffix.lower() != ".pdf"

    @property
    def size(self) -> tuple[float, float]:
        """Size of the first page, used until the user picks another."""
        return self.sizes[0]


def load(path: Path | str) -> Document:
    """Open a PDF or an image, or raise DocumentError."""
    path = Path(path)
    if not path.is_file():
        raise DocumentError("The file does not exist.")

    if path.suffix.lower() == ".pdf":
        return _load_pdf(path)
    if path.suffix.lower() not in images.IMAGE_EXTENSIONS:
        raise DocumentError(f"“{path.suffix}” files are not supported.")
    return _load_image(path)


def _load_pdf(path: Path) -> Document:
    data = path.read_bytes()
    if not data.startswith(b"%PDF"):
        raise DocumentError("The file is not a valid PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError("The PDF is password protected.")
        if not reader.pages:
            raise DocumentError("The PDF has no pages.")
        sizes = tuple(page_sizes(data))
    except DocumentError:
        raise
    except Exception as error:
        raise DocumentError(_friendly(error)) from error
    return Document(path=path, data=data, sizes=sizes)


def _load_image(path: Path) -> Document:
    try:
        pixel_width, pixel_height = images.pixel_size(path)
    except Exception as error:  # a broken image fails inside GdkPixbuf
        raise DocumentError(_friendly(error)) from error

    resolution = images.dpi(path)
    dpi_x, dpi_y = resolution or (FALLBACK_DPI, FALLBACK_DPI)
    width = pixel_width / dpi_x * 72.0
    height = pixel_height / dpi_y * 72.0
    return Document(
        path=path,
        data=images.render_pdf(path, width, height),
        sizes=((width, height),),
        resolution=resolution,
    )


def _friendly(error: Exception) -> str:
    text = str(error).strip()
    return text or error.__class__.__name__
