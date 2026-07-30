#!/usr/bin/env python3
"""Cross-platform CLI entry point for printing PDF files on KM_KOPIERSYSTEM.

Supports two backends transparently:
1. 'native': Windows with the official KONICA MINOLTA C650iSeriesPCL driver (KOBDrvAPIIF.dll + GDI).
2. 'raw': Driverless pure-Python PJL + PCL-XL 2.1 generator sent via raw spooling (CUPS 'lp -o raw'
   on macOS/Linux, or WinSpool RAW/XPS_PASS on Windows PCs using a Generic / IPP Class driver).
"""

from __future__ import annotations

import argparse
import getpass
import os
import struct
import sys
import tempfile

try:
    import pymupdf
except ImportError:
    sys.stderr.write("Error: PyMuPDF is not installed. Run: pip install pymupdf pillow\n")
    sys.exit(1)

try:
    import PIL  # noqa: F401
except ImportError:
    sys.stderr.write("Error: Pillow is not installed. Run: pip install pymupdf pillow\n")
    sys.exit(1)

from job_config import (
    BIND_LEFT,
    ORIENT_LANDSCAPE,
    ORIENT_PORTRAIT,
    PrintJobConfig,
    parse_page_range,
    resolve_binding_edge,
)
from km_driver import build_km_devmode, supports_native_km_driver
from pclxl_builder import KmPclXlBuilder
from raw_transport import QueueNotConfiguredError, RawQueueTransport

DEFAULT_PRINTER = r"\\print\KM_KOPIERSYSTEM" if sys.platform == "win32" else "KM_KOPIERSYSTEM"


def detect_pdf_info(pdf_path: str) -> tuple[int, int]:
    """Return (orientation_constant, total_pages) from the first page of pdf_path."""
    with pymupdf.open(pdf_path) as doc:
        if len(doc) == 0:
            raise ValueError(f"PDF has 0 pages: {pdf_path}")
        rect = doc[0].rect
        orient = ORIENT_LANDSCAPE if rect.width > rect.height else ORIENT_PORTRAIT
        return orient, len(doc)


def summarize_pjl(prn_path: str) -> None:
    """Print key @PJL SET commands from a generated dry-run .prn spool file."""
    size = os.path.getsize(prn_path)
    with open(prn_path, "rb") as f:
        header = f.read(4096)
    keys = {
        "USERNAME", "JOBNAME", "QTY", "PLANESINUSE", "DRIVERCOLORSELECT",
        "ORIENTATION", "PAPER", "MEDIASOURCE", "BINDING", "DUPLEX", "FINISH",
    }
    print(f"Dry-run output: {prn_path} ({size:,} bytes)")
    for raw_line in header.splitlines():
        if raw_line.startswith(b"@PJL SET "):
            line = raw_line.decode("ascii", errors="replace")
            key = line[9:].split("=", 1)[0].strip()
            if key in keys:
                print(f"  {line}")


def describe_duplex(cfg: PrintJobConfig) -> str:
    """Return a human-readable summary of the simplex/duplex flip configuration."""
    if cfg.sides == "1":
        return "Simplex"
    is_landscape = cfg.orientation == ORIENT_LANDSCAPE
    if (is_landscape and cfg.binding_edge == BIND_LEFT) or (not is_landscape and cfg.binding_edge != BIND_LEFT):
        return "Duplex Short-Edge"
    return "Duplex Long-Edge"


def run_native_backend(pdf_abs: str, page_indices: list[int], cfg: PrintJobConfig, dry_path: str | None) -> None:
    """Print using the local Windows Konica Minolta driver (KOBDrvAPIIF.dll + Win32 GDI)."""
    from gdi_spooler import GdiPdfSpooler

    devmode = build_km_devmode(cfg)
    dm_duplex = struct.unpack_from("<h", bytes(devmode[:100]), 94)[0]
    orient_label = "Landscape" if cfg.orientation == ORIENT_LANDSCAPE else "Portrait"
    duplex_label = {1: "Simplex", 2: "Duplex Long-Edge", 3: "Duplex Short-Edge"}.get(dm_duplex, str(dm_duplex))
    print(
        f"[Backend: native KM driver] {cfg.paper.upper()} {orient_label}, {duplex_label}, "
        f"tray={cfg.tray}, staple={cfg.staple}, color={cfg.color}, copies={cfg.copies}"
    )
    spooler = GdiPdfSpooler(cfg.printer, devmode)
    spooler.spool_document(
        pdf_path=pdf_abs,
        page_indices=page_indices,
        use_color=(cfg.color == "auto"),
        scale_mode=cfg.scale,
        dry_run_path=dry_path,
    )


def run_raw_backend(pdf_abs: str, page_indices: list[int], cfg: PrintJobConfig, dry_path: str | None) -> None:
    """Print driverlessly by building a PJL + PCL-XL 2.1 stream and submitting it raw to the queue."""
    orient_label = "Landscape" if cfg.orientation == ORIENT_LANDSCAPE else "Portrait"
    print(
        f"[Backend: driverless PJL+PCL-XL] {cfg.paper.upper()} {orient_label}, {describe_duplex(cfg)}, "
        f"tray={cfg.tray}, staple={cfg.staple}, color={cfg.color}, copies={cfg.copies}, user='{cfg.username}'"
    )
    builder = KmPclXlBuilder(cfg)
    if dry_path:
        builder.build_spool_file(pdf_abs, page_indices, dry_path)
        return

    fd, temp_prn = tempfile.mkstemp(prefix="km_job_", suffix=".prn")
    os.close(fd)
    try:
        builder.build_spool_file(pdf_abs, page_indices, temp_prn)
        RawQueueTransport.send_raw_file(cfg.printer, temp_prn, os.path.basename(pdf_abs))
    finally:
        if os.path.exists(temp_prn):
            os.remove(temp_prn)


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Print PDF files on KM_KOPIERSYSTEM (Windows, macOS, Linux; with or without vendor driver)."
    )
    parser.add_argument("pdf_files", nargs="+", help="Path(s) to PDF file(s) to print.")
    parser.add_argument("--printer", default=DEFAULT_PRINTER, help=f"Print queue name (default: {DEFAULT_PRINTER}).")
    parser.add_argument("--paper", choices=["a4", "a3"], default="a4", help="Paper size: a4 (default) or a3.")
    parser.add_argument(
        "--orientation",
        choices=["auto", "portrait", "landscape"],
        default="auto",
        help="Page orientation: auto (detect from PDF, default), portrait, or landscape.",
    )
    parser.add_argument("--sides", choices=["1", "2"], default="2", help="1 = 1-seitig (Simplex), 2 = 2-seitig (Duplex, default).")
    parser.add_argument(
        "--flip",
        choices=["auto", "long-edge", "short-edge"],
        default="auto",
        help="Duplex flip edge: auto (Portrait -> long-edge, Landscape -> short-edge; default), long-edge, or short-edge.",
    )
    parser.add_argument(
        "--tray",
        choices=["auto", "manual"],
        default="auto",
        help="Paper source: auto (default) or manual (Stapelblattanlage / manual bypass).",
    )
    parser.add_argument(
        "--staple",
        choices=["none", "left-corner", "left-2"],
        default="none",
        help="Stapling: none (default), left-corner (Linke Ecke / 1 staple top-left), or left-2 (2 Positionen L).",
    )
    parser.add_argument(
        "--color",
        choices=["grayscale", "auto"],
        default="grayscale",
        help="Color mode: grayscale (Graustufen, default) or auto (Auto-Farbe).",
    )
    parser.add_argument("--copies", type=int, default=1, help="Number of collated copies (default: 1).")
    parser.add_argument(
        "--scale",
        choices=["auto", "actual", "fit"],
        default="auto",
        help="Scaling: auto (100%% when PDF matches paper size, fit when different; default), actual, or fit.",
    )
    parser.add_argument("--pages", default=None, help="Optional 1-based page selection, e.g. '1-4' or '1,3,5-6'.")
    parser.add_argument(
        "--user",
        default=None,
        help="SafeQ username for @PJL SET USERNAME in driverless mode (defaults to current OS login name).",
    )
    parser.add_argument(
        "--backend",
        choices=["auto", "native", "raw"],
        default="auto",
        help="Backend: auto (native KM driver on Windows if available, else driverless raw PJL+PCL-XL; default), native, or raw.",
    )
    parser.add_argument(
        "--dry-run",
        default=None,
        metavar="PRN_FILE",
        help="Write PCL-XL/PJL spool output to a local .prn file instead of sending to the printer.",
    )
    return parser


def main() -> None:
    """CLI entry point."""
    args = build_parser().parse_args()
    if args.copies < 1:
        sys.stderr.write("Error: --copies must be >= 1.\n")
        sys.exit(1)

    missing = [p for p in args.pdf_files if not os.path.isfile(p)]
    if missing:
        sys.stderr.write(f"Error: PDF file(s) not found: {', '.join(missing)}\n")
        sys.exit(1)

    if args.dry_run and len(args.pdf_files) > 1:
        sys.stderr.write("Error: --dry-run supports a single PDF file per invocation.\n")
        sys.exit(1)

    dry_path = os.path.abspath(args.dry_run) if args.dry_run else None
    username = args.user or getpass.getuser()

    try:
        # Resolve queue upfront unless doing an offline driverless dry-run (--backend raw --dry-run).
        if dry_path and args.backend == "raw":
            resolved_queue = args.printer
        else:
            resolved_queue = RawQueueTransport.resolve_queue_name(args.printer)

        if args.backend == "auto":
            use_native = supports_native_km_driver(resolved_queue)
        elif args.backend == "native":
            if not supports_native_km_driver(resolved_queue):
                raise RuntimeError(
                    f"Queue '{resolved_queue}' does not have the native Konica Minolta Windows driver installed. "
                    "Use --backend auto or --backend raw instead."
                )
            use_native = True
        else:
            use_native = False

        for pdf_file in args.pdf_files:
            pdf_abs = os.path.abspath(pdf_file)
            detected_orient, total_pages = detect_pdf_info(pdf_abs)
            if args.orientation == "auto":
                orient = detected_orient
            elif args.orientation == "landscape":
                orient = ORIENT_LANDSCAPE
            else:
                orient = ORIENT_PORTRAIT

            page_indices = parse_page_range(args.pages, total_pages)
            binding_edge = resolve_binding_edge(orient, args.flip, args.staple)

            cfg = PrintJobConfig(
                printer=resolved_queue,
                paper=args.paper,
                orientation=orient,
                sides=args.sides,
                binding_edge=binding_edge,
                tray=args.tray,
                staple=args.staple,
                color=args.color,
                copies=args.copies,
                scale=args.scale,
                username=username,
            )

            if use_native:
                run_native_backend(pdf_abs, page_indices, cfg, dry_path)
            else:
                run_raw_backend(pdf_abs, page_indices, cfg, dry_path)

            if dry_path and os.path.isfile(dry_path):
                summarize_pjl(dry_path)
    except QueueNotConfiguredError as exc:
        sys.stderr.write(f"\n{exc}\n")
        sys.exit(2)
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
