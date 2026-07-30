"""Platform-independent configuration model and validation helpers for Konica Minolta print jobs."""

from __future__ import annotations

from dataclasses import dataclass

ORIENT_PORTRAIT = 1
ORIENT_LANDSCAPE = 2

# Physical binding edge constants matching Konica Minolta's driver semantics:
# - Portrait (210x297): Left edge (14) is the 297 mm LONG edge; Top edge (17) is the 210 mm SHORT edge.
# - Landscape (420x297): Left edge (14) is the 297 mm SHORT edge; Top edge (17) is the 420 mm LONG edge.
BIND_LEFT = 14
BIND_TOP = 17


@dataclass(frozen=True)
class PrintJobConfig:
    """Normalized parameters for printing a single PDF document."""

    printer: str
    paper: str
    orientation: int
    sides: str
    binding_edge: int
    tray: str
    staple: str
    color: str
    copies: int
    scale: str
    username: str


def resolve_binding_edge(orientation: int, flip: str, staple: str) -> int:
    """Map orientation and requested duplex flip edge to Konica Minolta's physical binding edge.

    With 'auto', Portrait uses long-edge (left) and Landscape uses short-edge (also left,
    turning pages left-to-right across the short vertical edge so the back side is upright).
    """
    if flip == "auto":
        return BIND_LEFT

    is_landscape = orientation == ORIENT_LANDSCAPE
    if flip == "short-edge":
        return BIND_LEFT if is_landscape else BIND_TOP
    if flip == "long-edge":
        if staple == "left-2" and is_landscape:
            raise ValueError(
                "Cannot combine 2-point left stapling (--staple left-2) with "
                "--flip long-edge (top binding) in Landscape."
            )
        return BIND_TOP if is_landscape else BIND_LEFT
    raise ValueError(f"Unsupported flip mode: {flip}")


def parse_page_range(spec: str | None, total_pages: int) -> list[int]:
    """Convert a 1-based page range specification (e.g. '1-3,5') into 0-based page indices."""
    if not spec:
        return list(range(total_pages))

    indices: list[int] = []
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_s, end_s = token.split("-", 1)
            start, end = int(start_s), int(end_s)
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"Invalid page range '{token}' for document with {total_pages} pages.")
            indices.extend(range(start - 1, end))
        else:
            page_num = int(token)
            if page_num < 1 or page_num > total_pages:
                raise ValueError(f"Page number {page_num} out of range (1..{total_pages}).")
            indices.append(page_num - 1)
    if not indices:
        raise ValueError("Page selection is empty.")
    return indices
