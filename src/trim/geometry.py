"""Units, paper sizes and the placement geometry shared by preview and export.

All lengths are PDF points (1/72 inch) with the origin at the bottom-left
corner of the paper, matching PDF user space. Nothing here is rounded.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from gettext import gettext as _

POINTS_PER_INCH = 72.0
POINTS_PER_MM = POINTS_PER_INCH / 25.4

#: Tolerance for comparing lengths that should be equal (about 0.0035 mm).
EPSILON = 1e-5


def mm(value: float) -> float:
    """Convert millimetres to points."""
    return value * POINTS_PER_MM


def inch(value: float) -> float:
    """Convert inches to points."""
    return value * POINTS_PER_INCH


class Unit(Enum):
    """A measurement unit the user can work in."""

    MILLIMETER = "mm"
    CENTIMETER = "cm"
    INCH = "in"
    POINT = "pt"

    @property
    def points(self) -> float:
        """Size of one unit in points."""
        return {
            Unit.MILLIMETER: POINTS_PER_MM,
            Unit.CENTIMETER: POINTS_PER_MM * 10,
            Unit.INCH: POINTS_PER_INCH,
            Unit.POINT: 1.0,
        }[self]

    @property
    def digits(self) -> int:
        """Decimal places worth showing for this unit."""
        return {
            Unit.MILLIMETER: 1,
            Unit.CENTIMETER: 2,
            Unit.INCH: 2,
            Unit.POINT: 1,
        }[self]

    @property
    def step(self) -> float:
        """Spin-button step increment for this unit."""
        return {
            Unit.MILLIMETER: 1.0,
            Unit.CENTIMETER: 0.1,
            Unit.INCH: 0.05,
            Unit.POINT: 1.0,
        }[self]

    def from_points(self, points: float) -> float:
        return points / self.points

    def to_points(self, value: float) -> float:
        return value * self.points

    def format(self, points: float, digits: int | None = None) -> str:
        value = self.from_points(points)
        return f"{value:.{digits if digits is not None else self.digits}f} {self.value}"


@dataclass(frozen=True)
class Paper:
    """A named sheet size, always stored portrait."""

    key: str
    label: str
    width: float
    height: float

    def rotated(self) -> Paper:
        return replace(self, width=self.height, height=self.width)


PAPERS: tuple[Paper, ...] = (
    Paper("a0", "A0", mm(841), mm(1189)),
    Paper("a1", "A1", mm(594), mm(841)),
    Paper("a2", "A2", mm(420), mm(594)),
    Paper("a3", "A3", mm(297), mm(420)),
    Paper("a4", "A4", mm(210), mm(297)),
    Paper("a5", "A5", mm(148), mm(210)),
    Paper("a6", "A6", mm(105), mm(148)),
    Paper("letter", _("US Letter"), inch(8.5), inch(11)),
    Paper("legal", _("US Legal"), inch(8.5), inch(14)),
    Paper("tabloid", _("US Tabloid"), inch(11), inch(17)),
    Paper("ledger", _("US Ledger"), inch(17), inch(11)),
    Paper("executive", _("US Executive"), inch(7.25), inch(10.5)),
)

CUSTOM_PAPER = "custom"
PAPERS_BY_KEY: dict[str, Paper] = {paper.key: paper for paper in PAPERS}


def paper_for(key: str) -> Paper:
    """Look up a preset, falling back to A4 for unknown keys."""
    return PAPERS_BY_KEY.get(key, PAPERS_BY_KEY["a4"])


@dataclass(frozen=True)
class Rect:
    """An axis-aligned rectangle in points."""

    x: float
    y: float
    width: float
    height: float

    @property
    def left(self) -> float:
        return self.x

    @property
    def bottom(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def top(self) -> float:
        return self.y + self.height

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2

    def inflate(self, amount: float) -> Rect:
        return Rect(
            self.x - amount,
            self.y - amount,
            self.width + 2 * amount,
            self.height + 2 * amount,
        )

    def contains(self, other: Rect, tolerance: float = EPSILON) -> bool:
        return (
            other.left >= self.left - tolerance
            and other.bottom >= self.bottom - tolerance
            and other.right <= self.right + tolerance
            and other.top <= self.top + tolerance
        )


class ScaleMode(Enum):
    """How the source page size turns into the finished document size."""

    ACTUAL = "actual"
    FIT = "fit"
    CUSTOM = "custom"


@dataclass(frozen=True)
class MarkOptions:
    """Crop mark appearance. Lengths and thickness are points."""

    enabled: bool = True
    length: float = mm(5)
    thickness: float = 0.25
    offset: float = mm(2)
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    dashed: bool = False
    full_length: bool = False


@dataclass(frozen=True)
class LayoutOptions:
    """Everything the user can change about the placement."""

    paper_width: float = PAPERS_BY_KEY["a4"].width
    paper_height: float = PAPERS_BY_KEY["a4"].height
    finish_width: float = PAPERS_BY_KEY["a4"].width
    finish_height: float = PAPERS_BY_KEY["a4"].height
    scale_mode: ScaleMode = ScaleMode.ACTUAL
    scale_percent: float = 100.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    bleed: float = 0.0
    marks: MarkOptions = MarkOptions()
    unit: Unit = Unit.MILLIMETER


class IssueLevel(Enum):
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class Issue:
    """Something the user should know before printing."""

    level: IssueLevel
    message: str


Segment = tuple[float, float, float, float]


@dataclass(frozen=True)
class Layout:
    """A solved placement: where the document and the marks sit on the paper."""

    paper: Rect
    content: Rect
    bleed: Rect | None
    scale: float
    marks: tuple[Segment, ...]
    cut_lines: tuple[Segment, ...]
    issues: tuple[Issue, ...]
    source_width: float
    source_height: float
    unit: Unit = Unit.MILLIMETER


def _mark_gap(options: LayoutOptions) -> float:
    """Distance from the trim edge to the inner end of a mark.

    Marks start outside the bleed area so they never overlap printed content.
    """
    return options.bleed + options.marks.offset


def crop_marks(content: Rect, options: LayoutOptions) -> tuple[Segment, ...]:
    """Return the eight trim mark segments, two per corner."""
    gap = _mark_gap(options)
    start = gap
    end = gap + options.marks.length
    left, right, bottom, top = content.left, content.right, content.bottom, content.top
    return (
        (left - end, top, left - start, top),
        (right + start, top, right + end, top),
        (left - end, bottom, left - start, bottom),
        (right + start, bottom, right + end, bottom),
        (left, top - end, left, top - start),
        (left, bottom + start, left, bottom + end),
        (right, top - end, right, top - start),
        (right, bottom + start, right, bottom + end),
    )


def cut_lines(paper: Rect, content: Rect) -> tuple[Segment, ...]:
    """Four lines along the trim edges, spanning the whole sheet."""
    left, right, bottom, top = content.left, content.right, content.bottom, content.top
    return (
        (paper.left, top, paper.right, top),
        (paper.left, bottom, paper.right, bottom),
        (left, paper.bottom, left, paper.top),
        (right, paper.bottom, right, paper.top),
    )


def _scale_for(source_width: float, source_height: float, options: LayoutOptions) -> float:
    if options.scale_mode is ScaleMode.ACTUAL:
        return 1.0
    if options.scale_mode is ScaleMode.CUSTOM:
        return max(options.scale_percent, 0.1) / 100.0
    if source_width <= 0 or source_height <= 0:
        return 1.0
    return min(options.finish_width / source_width, options.finish_height / source_height)


def compute_layout(
    source_width: float,
    source_height: float,
    options: LayoutOptions,
    printable: Rect | None = None,
) -> Layout:
    """Place a page of `source_width` x `source_height` points on the paper.

    `printable` is the area a printer can actually reach, when known.
    """
    unit = options.unit
    paper = Rect(0.0, 0.0, options.paper_width, options.paper_height)
    scale = _scale_for(source_width, source_height, options)
    width = source_width * scale
    height = source_height * scale
    content = Rect(
        (paper.width - width) / 2 + options.offset_x,
        (paper.height - height) / 2 + options.offset_y,
        width,
        height,
    )
    bleed = content.inflate(options.bleed) if options.bleed > 0 else None
    # Full-length lines run along the trim edges across the whole sheet, so they
    # already cover where the eight short marks would be: drawing both would make
    # the mark length a setting with no visible effect.
    full_length = options.marks.enabled and options.marks.full_length
    marks = (
        crop_marks(content, options)
        if options.marks.enabled and not options.marks.full_length
        else ()
    )
    lines = cut_lines(paper, content) if full_length else ()

    issues: list[Issue] = []
    if width > paper.width + EPSILON or height > paper.height + EPSILON:
        issues.append(
            Issue(
                IssueLevel.WARNING,
                _("The document ({width} × {height}) is larger than the paper ({paper}).").format(
                    width=unit.format(width),
                    height=unit.format(height),
                    paper=f"{unit.format(paper.width)} × {unit.format(paper.height)}",
                ),
            )
        )
    elif not paper.contains(content):
        issues.append(Issue(IssueLevel.WARNING, _("The document extends beyond the paper edge.")))

    if bleed is not None and not paper.contains(bleed):
        issues.append(Issue(IssueLevel.WARNING, _("The bleed extends beyond the paper.")))

    if marks and any(not paper.contains(_segment_rect(segment)) for segment in marks):
        issues.append(Issue(IssueLevel.WARNING, _("The crop marks extend beyond the paper.")))
    elif marks and printable is not None:
        if any(not printable.contains(_segment_rect(segment)) for segment in marks):
            issues.append(
                Issue(IssueLevel.WARNING, _("The crop marks fall outside the printable area."))
            )

    return Layout(
        paper=paper,
        content=content,
        bleed=bleed,
        scale=scale,
        marks=marks,
        cut_lines=lines,
        issues=tuple(issues),
        source_width=source_width,
        source_height=source_height,
        unit=unit,
    )


def _segment_rect(segment: Segment) -> Rect:
    x1, y1, x2, y2 = segment
    return Rect(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
