"""Driverless Konica Minolta PJL + PCL-XL 2.1 spool stream generator.

Generates a self-contained PJL + PCL-XL 2.1 print stream in pure Python (using PyMuPDF
and Pillow baseline DCT JPEG encoding) that is opcode-compatible with the official
KONICA MINOLTA C650iSeriesPCL driver, enabling full finishing support (duplex, short-edge
A3 landscape flip, manual bypass tray, corner/2-point left stapling, grayscale/auto-color)
on macOS, Linux, and Windows PCs without a vendor printer driver.
"""

from __future__ import annotations

import os
import struct
import uuid
import pymupdf

from job_config import BIND_LEFT, ORIENT_LANDSCAPE, PrintJobConfig

DPI = 600
MARGIN_PX = 100  # 4.23 mm hardware unprintable margin at 600 DPI

# Physical paper dimensions in pixels at 600 DPI: (short_side_px, long_side_px)
PAPER_DIMENSIONS_600DPI = {
    "a4": (4960, 7014),  # 210 x 297 mm
    "a3": (7014, 9920),  # 297 x 420 mm
}

PCLXL_MEDIA_SIZE = {
    "a4": 2,  # eA4Paper
    "a3": 5,  # eA3Paper
}

PCLXL_MEDIA_SOURCE = {
    "auto": 1,    # eAutoSelect
    "manual": 2,  # eManualFeed (Stapelblattanlage)
}

PJL_FINISH_MAP = {
    "none": "NONE",
    "left-corner": "LEFT1POINT",
    "left-2": "ANY2POINT",
}

UEL = b"\x1b%-12345X"


class KmPclXlBuilder:
    """Builds a Konica Minolta PJL + PCL-XL 2.1 print job file from a PDF document."""

    def __init__(self, cfg: PrintJobConfig) -> None:
        self._cfg = cfg

    def build_spool_file(self, pdf_path: str, page_indices: list[int], output_prn_path: str) -> None:
        """Render page_indices of pdf_path into a complete PJL + PCL-XL 2.1 file at output_prn_path."""
        doc_name = os.path.basename(pdf_path)
        short_px, long_px = PAPER_DIMENSIONS_600DPI[self._cfg.paper]
        is_landscape = self._cfg.orientation == ORIENT_LANDSCAPE
        phys_w, phys_h = (long_px, short_px) if is_landscape else (short_px, long_px)
        printable_w = phys_w - 2 * MARGIN_PX
        printable_h = phys_h - 2 * MARGIN_PX

        with pymupdf.open(pdf_path) as doc, open(output_prn_path, "wb") as out:
            out.write(self._build_pjl_header(doc_name))
            out.write(self._build_session_header())

            use_color = self._cfg.color == "auto"
            for step, page_idx in enumerate(page_indices, 1):
                page = doc[page_idx]
                jpeg_bytes, img_w, img_h, cursor_x, cursor_y = self._render_page_jpeg(
                    page, phys_w, phys_h, printable_w, printable_h, use_color
                )
                out.write(
                    self._build_page_block(
                        jpeg_bytes=jpeg_bytes,
                        img_w=img_w,
                        img_h=img_h,
                        cursor_x=cursor_x,
                        cursor_y=cursor_y,
                        printable_w=printable_w,
                        printable_h=printable_h,
                        is_landscape=is_landscape,
                        use_color=use_color,
                    )
                )
                print(f"  Encoded page {page_idx + 1} ({step}/{len(page_indices)}, {img_w}x{img_h} px, {len(jpeg_bytes):,} B JPEG)")

            out.write(self._build_session_trailer())

    def _build_pjl_header(self, doc_name: str) -> bytes:
        """Construct the Konica Minolta PJL job header with finishing and SafeQ commands."""
        cfg = self._cfg
        job_id = uuid.uuid4().hex[:26].upper()
        safe_user = cfg.username.replace('"', "")
        safe_job = doc_name.replace('"', "")
        is_color = cfg.color == "auto"
        orient_str = "LANDSCAPE" if cfg.orientation == ORIENT_LANDSCAPE else "PORTRAIT"
        paper_str = cfg.paper.upper()
        media_src_str = "MANUALFEED" if cfg.tray == "manual" else "AUTO"
        binding_str = "LEFT" if cfg.binding_edge == BIND_LEFT else "TOP"
        duplex_str = "ON" if cfg.sides == "2" else "OFF"
        finish_str = PJL_FINISH_MAP[cfg.staple]
        custom_paper = "M,2970,4200" if cfg.paper == "a3" else "M,2100,2970"

        lines = [
            f"@PJL JOB",
            f"@PJL COMMENT",
            f'@PJL SET USERNAME = "{safe_user}"',
            f"@PJL SET KMCOETYPE = 2",
            f'@PJL SET DRIVERJOBID = "{job_id}"',
            f"@PJL SET STRINGCODESET = UTF8",
            f"@PJL SET BITSPERPIXEL = 8",
            f"@PJL SET RESOLUTION = {DPI}",
            f'@PJL SET JOBNAME = "{safe_job}"',
            f"@PJL SET KMDRIVER=ON",
            f"@PJL SET HOLD = OFF",
            f"@PJL SET BOXHOLDTYPE = PUBLIC",
            f"@PJL SET KMCERTSIMPLEAUTHREQ = OFF",
            f"@PJL SET QTY = {cfg.copies}",
            f"@PJL SET PLANESINUSE = {3 if is_color else 1}",
            f"@PJL SET MLT2COLOR = OFF",
            f"@PJL SET DRIVERCOLORSELECT = {'COLOR' if is_color else 'GRAYSCALE'}",
            f"@PJL SET QUALITYADJUSTMODE = SIMPLE",
            f"@PJL SET COLORMATCHING = AUTO",
            f"@PJL SET NEUGRAY = AUTO",
            f"@PJL SET SCREEN = AUTO",
            f"@PJL SET SMOOTHING = AUTO",
            f"@PJL SET GLOSSYMODE = OFF",
            f"@PJL SET ORIENTATION = {orient_str}",
            f"@PJL SET PAPER = {paper_str}",
            f"@PJL SET MEDIASOURCE = {media_src_str}",
            f"@PJL SET MEDIATYPE = PAPER",
            f"@PJL SET MEDIAWEIGHT = NORMAL",
            f"@PJL SET MEDIACOLOR = NONE",
            f"@PJL SET MEDIAPREPRINTED = OFF",
            f"@PJL SET BINDING = {binding_str}",
            f"@PJL SET DUPLEX = {duplex_str}",
            f"@PJL SET FINISH = {finish_str}",
            f"@PJL SET FOLDING = OFF",
            f"@PJL SET PUNCH = OFF",
            f"@PJL SET JOBOFFSET = OFF",
            f"@PJL SET OUTBIN = DEFAULT",
            f"@PJL SET EDGEMATCHING = FINISH",
            f"@PJL SET LAYOUT = NORMAL",
            f"@PJL SET RECTOUTMODE = ON",
            f'@PJL SET CUSTOMPAPER0 = "{custom_paper}"',
            f"@PJL SET TONERSAVE = OFF",
            f"@PJL ENTER LANGUAGE = PCLXL",
        ]
        return UEL + ("\r\n".join(lines) + "\r\n").encode("utf-8")

    @staticmethod
    def _build_session_header() -> bytes:
        """Return PCL-XL 2.1 stream header, BeginSession (0x41), and OpenDataSource (0x48)."""
        return (
            b") HP-PCL XL;2;1;\n"
            + struct.pack("<BHHBB", 0xD1, DPI, DPI, 0xF8, 0x89)  # UnitsPerMeasure (600, 600)
            + bytes([0xC0, 0x00, 0xF8, 0x86])                    # Measure = eInch
            + bytes([0xC0, 0x02, 0xF8, 0x8F, 0x41])              # ErrorReport = eErrorPage, BeginSession
            + bytes([0xC0, 0x00, 0xF8, 0x88])                    # SourceType = eDefaultDataSource
            + bytes([0xC0, 0x01, 0xF8, 0x82, 0x48])              # DataOrg = eBinaryLowByteFirst, OpenDataSource
        )

    @staticmethod
    def _build_session_trailer() -> bytes:
        """Return CloseDataSource (0x49), EndSession (0x42), and PJL EOJ trailer."""
        return bytes([0x49, 0x42]) + UEL + b"@PJL EOJ\r\n" + UEL

    def _render_page_jpeg(
        self,
        page: pymupdf.Page,
        phys_w: int,
        phys_h: int,
        printable_w: int,
        printable_h: int,
        use_color: bool,
    ) -> tuple[bytes, int, int, int, int]:
        """Rasterize a PDF page into a baseline DCT (SOF0) JFIF JPEG within the printable area."""
        rect = page.rect
        pts_w, pts_h = rect.width, rect.height
        rotate_deg = 90 if ((phys_w > phys_h) != (pts_w > pts_h)) else 0
        if rotate_deg:
            pts_w, pts_h = pts_h, pts_w

        actual_px_w = pts_w * DPI / 72.0
        actual_px_h = pts_h * DPI / 72.0
        tol = 5.0 / 25.4 * DPI
        same_size = abs(actual_px_w - phys_w) <= tol and abs(actual_px_h - phys_h) <= tol
        cs = pymupdf.csRGB if use_color else pymupdf.csGRAY

        if self._cfg.scale == "actual" or (self._cfg.scale == "auto" and same_size):
            # Render at exact 100% scale and crop the outer 4.23 mm hardware margin so (0, 0) aligns 1:1.
            mat = pymupdf.Matrix(DPI / 72.0, DPI / 72.0)
            if rotate_deg:
                mat = mat.prerotate(rotate_deg)
            full_pix = page.get_pixmap(matrix=mat, colorspace=cs, alpha=False)
            x0 = min(MARGIN_PX, max(0, full_pix.width - 1))
            y0 = min(MARGIN_PX, max(0, full_pix.height - 1))
            x1 = min(full_pix.width, MARGIN_PX + printable_w)
            y1 = min(full_pix.height, MARGIN_PX + printable_h)
            cropped = pymupdf.Pixmap(cs, pymupdf.IRect(0, 0, x1 - x0, y1 - y0), False)
            cropped.copy(full_pix, pymupdf.IRect(x0, y0, x1, y1))
            # Hardware PCL-XL RIPs require Baseline DCT (SOF0, progressive=False), never Progressive (SOF2).
            jpg = cropped.pil_tobytes(format="JPEG", quality=92, progressive=False, subsampling=2)
            return jpg, cropped.width, cropped.height, 0, 0

        scale_factor = min(printable_w / actual_px_w, printable_h / actual_px_h)
        mat = pymupdf.Matrix((DPI / 72.0) * scale_factor, (DPI / 72.0) * scale_factor)
        if rotate_deg:
            mat = mat.prerotate(rotate_deg)
        pix = page.get_pixmap(matrix=mat, colorspace=cs, alpha=False)
        cursor_x = max(0, (printable_w - pix.width) // 2)
        cursor_y = max(0, (printable_h - pix.height) // 2)
        jpg = pix.pil_tobytes(format="JPEG", quality=92, progressive=False, subsampling=2)
        return jpg, pix.width, pix.height, cursor_x, cursor_y

    def _build_page_block(
        self,
        jpeg_bytes: bytes,
        img_w: int,
        img_h: int,
        cursor_x: int,
        cursor_y: int,
        printable_w: int,
        printable_h: int,
        is_landscape: bool,
        use_color: bool,
    ) -> bytes:
        """Wrap a baseline JPEG page image in PCL-XL 2.1 BeginPage..EndPage operators."""
        media_src = PCLXL_MEDIA_SOURCE[self._cfg.tray]
        orient_byte = 1 if is_landscape else 0
        media_size = PCLXL_MEDIA_SIZE[self._cfg.paper]

        parts = [
            # BeginPage (0x43) with MediaSource, Orientation, and MediaSize
            bytes([0xC0, media_src, 0xF8, 0x26]),
            bytes([0xC0, orient_byte, 0xF8, 0x28]),
            bytes([0xC0, media_size, 0xF8, 0x25, 0x43]),
            # PageOrigin (100, 100), PageScale (1.0, 1.0), SetClipToPage
            struct.pack("<BhhBBB", 0xD3, MARGIN_PX, MARGIN_PX, 0xF8, 0x2A, 0x75),
            struct.pack("<BffBBBB", 0xD5, 1.0, 1.0, 0xF8, 0x2B, 0x77, 0x69),
            # PaintTxMode=Opaque, SourceTxMode=Opaque, ROP3=SRCCOPY (0xCC), HalftoneMethod
            bytes([0xC0, 0x00, 0xF8, 0x2D, 0x78]),
            bytes([0xC0, 0x00, 0xF8, 0x2D, 0x7C]),
            bytes([0xC0, 0xCC, 0xF8, 0x2C, 0x7B]),
            bytes([0xC0, 0x01, 0xF8, 0x54, 0x7F]),
            # SetClipRectangle (0, 0, printable_w, printable_h), NullPen, NullBrush
            struct.pack("<BhhhhBBBBBBB", 0xE3, 0, 0, printable_w, printable_h, 0xF8, 0x42, 0xC0, 0x00, 0xF8, 0x53, 0x68),
            bytes([0xC0, 0x00, 0xF8, 0x04, 0x63]),
            bytes([0xC0, 0x00, 0xF8, 0x05, 0x79]),
        ]

        if use_color:
            # Direct RGB color space (ColorSpace = eRGB, ColorMapping = eDirectPixel)
            parts.append(bytes([0xC0, 0x02, 0xF8, 0x03, 0x6A]))
            color_mapping = 0x00
        else:
            # Indexed 8-bit grayscale palette matching KONICA MINOLTA C650iSeriesPCL output
            identity_lut = bytes(range(256))
            parts.append(
                bytes([0xC0, 0x01, 0xF8, 0x03, 0xC0, 0x02, 0xF8, 0x02, 0xC8, 0xC1, 0x00, 0x01])
                + identity_lut
                + bytes([0xF8, 0x06, 0x6A])
            )
            color_mapping = 0x01

        parts.extend([
            # SetCursor(cursor_x, cursor_y)
            struct.pack("<BhhBBB", 0xD3, cursor_x, cursor_y, 0xF8, 0x4C, 0x6B),
            # BeginImage (0xB0)
            bytes([0xC0, color_mapping, 0xF8, 0x64]),
            bytes([0xC0, 0x02, 0xF8, 0x62]),  # ColorDepth = e8Bit
            struct.pack("<BHBB", 0xC1, img_w, 0xF8, 0x6C),
            struct.pack("<BHBB", 0xC1, img_h, 0xF8, 0x6B),
            struct.pack("<BHHBBB", 0xD1, img_w, img_h, 0xF8, 0x67, 0xB0),
            # ReadImage (0xB1) with CompressMode = eJPEGCompression (2) and uint32 dataLength (0xFA)
            struct.pack("<BHBB", 0xC1, 0, 0xF8, 0x6D),
            struct.pack("<BHBB", 0xC1, img_h, 0xF8, 0x63),
            bytes([0xC0, 0x02, 0xF8, 0x65, 0xB1]),
            struct.pack("<BI", 0xFA, len(jpeg_bytes)),
            jpeg_bytes,
            # EndImage (0xB2), MediaCopies = 1, EndPage (0x44)
            bytes([0xB2, 0xC1, 0x01, 0x00, 0xF8, 0x31, 0x44]),
        ])
        return b"".join(parts)
