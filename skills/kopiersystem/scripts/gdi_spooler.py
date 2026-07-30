"""Win32 GDI PDF page rasterizer and print spooler using PyMuPDF.

Renders selected PDF pages at native printer DPI (8-bit grayscale or 32-bit BGRA color)
and blits them onto a Windows printer device context at 100% Actual Size or proportional fit.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import pymupdf

HORZRES = 8
VERTRES = 10
LOGPIXELSX = 88
LOGPIXELSY = 90
PHYSICALWIDTH = 110
PHYSICALHEIGHT = 111
PHYSICALOFFSETX = 112
PHYSICALOFFSETY = 113
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0


class _DOCINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_int),
        ("lpszDocName", wintypes.LPCWSTR),
        ("lpszOutput", wintypes.LPCWSTR),
        ("lpszDatatype", wintypes.LPCWSTR),
        ("fwType", wintypes.DWORD),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RGBQUAD(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", ctypes.c_ubyte),
        ("rgbGreen", ctypes.c_ubyte),
        ("rgbRed", ctypes.c_ubyte),
        ("rgbReserved", wintypes.BYTE),
    ]


class _BITMAPINFO_GRAY8(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", _RGBQUAD * 256),
    ]


class _BITMAPINFO_BGRA32(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
    ]


class GdiPdfSpooler:
    """Renders PDF documents via PyMuPDF and spools them to a Win32 GDI printer DC."""

    def __init__(self, printer: str, devmode: ctypes.Array[ctypes.c_ubyte]) -> None:
        self._printer = printer
        self._devmode = devmode
        self._gdi32 = self._bind_gdi32()

    @staticmethod
    def _bind_gdi32() -> ctypes.WinDLL:
        gdi32 = ctypes.WinDLL("gdi32.dll")
        gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
        gdi32.CreateDCW.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.GetDeviceCaps.restype = ctypes.c_int
        gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(_DOCINFOW)]
        gdi32.StartDocW.restype = ctypes.c_int
        gdi32.StartPage.argtypes = [wintypes.HDC]
        gdi32.StartPage.restype = ctypes.c_int
        gdi32.EndPage.argtypes = [wintypes.HDC]
        gdi32.EndPage.restype = ctypes.c_int
        gdi32.EndDoc.argtypes = [wintypes.HDC]
        gdi32.EndDoc.restype = ctypes.c_int
        gdi32.AbortDoc.argtypes = [wintypes.HDC]
        gdi32.StretchDIBits.argtypes = [
            wintypes.HDC,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p,
            wintypes.UINT, wintypes.DWORD,
        ]
        gdi32.StretchDIBits.restype = ctypes.c_int
        return gdi32

    @staticmethod
    def _compute_render_plan(
        page_rect: pymupdf.Rect,
        dpi_x: int,
        dpi_y: int,
        phys_w: int,
        phys_h: int,
        horz_res: int,
        vert_res: int,
        off_x: int,
        off_y: int,
        scale_mode: str,
    ) -> tuple[pymupdf.Matrix, int, int]:
        """Compute the PyMuPDF render matrix and GDI destination (dst_x, dst_y) in device pixels."""
        pts_w, pts_h = page_rect.width, page_rect.height
        rotate_deg = 90 if ((phys_w > phys_h) != (pts_w > pts_h)) else 0
        if rotate_deg:
            pts_w, pts_h = pts_h, pts_w

        actual_px_w = pts_w * dpi_x / 72.0
        actual_px_h = pts_h * dpi_y / 72.0
        tol_x = 5.0 / 25.4 * dpi_x
        tol_y = 5.0 / 25.4 * dpi_y

        same_paper_size = abs(actual_px_w - phys_w) <= tol_x and abs(actual_px_h - phys_h) <= tol_y
        if scale_mode == "actual" or (scale_mode == "auto" and same_paper_size):
            mat = pymupdf.Matrix(dpi_x / 72.0, dpi_y / 72.0)
            if rotate_deg:
                mat = mat.prerotate(rotate_deg)
            return mat, -off_x, -off_y

        scale_factor = min(horz_res / actual_px_w, vert_res / actual_px_h)
        mat = pymupdf.Matrix((dpi_x / 72.0) * scale_factor, (dpi_y / 72.0) * scale_factor)
        if rotate_deg:
            mat = mat.prerotate(rotate_deg)
        target_w = int(round(actual_px_w * scale_factor))
        target_h = int(round(actual_px_h * scale_factor))
        return mat, max(0, (horz_res - target_w) // 2), max(0, (vert_res - target_h) // 2)

    def spool_document(
        self,
        pdf_path: str,
        page_indices: list[int],
        use_color: bool,
        scale_mode: str,
        dry_run_path: str | None = None,
    ) -> None:
        """Render and spool the specified 0-based page_indices of pdf_path."""
        gdi = self._gdi32
        with pymupdf.open(pdf_path) as doc:
            hdc = gdi.CreateDCW("WINSPOOL", self._printer, None, self._devmode)
            if not hdc:
                raise RuntimeError(f"CreateDCW failed for printer '{self._printer}'.")

            try:
                dpi_x = gdi.GetDeviceCaps(hdc, LOGPIXELSX)
                dpi_y = gdi.GetDeviceCaps(hdc, LOGPIXELSY)
                horz_res = gdi.GetDeviceCaps(hdc, HORZRES)
                vert_res = gdi.GetDeviceCaps(hdc, VERTRES)
                phys_w = gdi.GetDeviceCaps(hdc, PHYSICALWIDTH)
                phys_h = gdi.GetDeviceCaps(hdc, PHYSICALHEIGHT)
                off_x = gdi.GetDeviceCaps(hdc, PHYSICALOFFSETX)
                off_y = gdi.GetDeviceCaps(hdc, PHYSICALOFFSETY)

                bmi_gray = _BITMAPINFO_GRAY8()
                bmi_gray.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                bmi_gray.bmiHeader.biPlanes = 1
                bmi_gray.bmiHeader.biBitCount = 8
                bmi_gray.bmiHeader.biCompression = BI_RGB
                for i in range(256):
                    bmi_gray.bmiColors[i].rgbRed = i
                    bmi_gray.bmiColors[i].rgbGreen = i
                    bmi_gray.bmiColors[i].rgbBlue = i

                bmi_color = _BITMAPINFO_BGRA32()
                bmi_color.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                bmi_color.bmiHeader.biPlanes = 1
                bmi_color.bmiHeader.biBitCount = 32
                bmi_color.bmiHeader.biCompression = BI_RGB

                doc_name = os.path.basename(pdf_path)
                doc_info = _DOCINFOW(ctypes.sizeof(_DOCINFOW), doc_name, dry_run_path, None, 0)
                job_id = gdi.StartDocW(hdc, ctypes.byref(doc_info))
                if job_id <= 0:
                    raise RuntimeError(f"StartDocW failed for '{doc_name}' (code {job_id}).")

                target_desc = dry_run_path if dry_run_path else self._printer
                print(f"Job {job_id}: '{doc_name}' -> {target_desc} ({len(page_indices)} page(s), {dpi_x}x{dpi_y} DPI)")

                try:
                    for step, page_idx in enumerate(page_indices, 1):
                        page = doc[page_idx]
                        mat, dst_x, dst_y = self._compute_render_plan(
                            page.rect, dpi_x, dpi_y, phys_w, phys_h, horz_res, vert_res, off_x, off_y, scale_mode
                        )
                        if use_color:
                            # 32-bit RGBA is always 4-byte row-aligned; swap R <-> B via C-speed slice assignment.
                            pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=True)
                            w, h_px = pix.width, pix.height
                            bgra = bytearray(pix.samples)
                            red = bgra[0::4]
                            bgra[0::4] = bgra[2::4]
                            bgra[2::4] = red
                            buf = (ctypes.c_char * len(bgra)).from_buffer(bgra)
                            bmi_color.bmiHeader.biWidth = w
                            bmi_color.bmiHeader.biHeight = -h_px
                            bmi_color.bmiHeader.biSizeImage = len(bgra)
                            bmi_ptr = ctypes.byref(bmi_color)
                        else:
                            pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csGRAY, alpha=False)
                            w, h_px = pix.width, pix.height
                            stride = (w + 3) & ~3
                            raw = pix.samples
                            if stride == w:
                                buf = ctypes.create_string_buffer(raw, len(raw))
                            else:
                                padded = bytearray(stride * h_px)
                                mv = memoryview(raw)
                                for row in range(h_px):
                                    padded[row * stride : row * stride + w] = mv[row * w : (row + 1) * w]
                                buf = (ctypes.c_char * len(padded)).from_buffer(padded)
                            bmi_gray.bmiHeader.biWidth = w
                            bmi_gray.bmiHeader.biHeight = -h_px
                            bmi_gray.bmiHeader.biSizeImage = stride * h_px
                            bmi_ptr = ctypes.byref(bmi_gray)

                        if gdi.StartPage(hdc) <= 0:
                            raise RuntimeError(f"StartPage failed on PDF page {page_idx + 1}.")
                        if gdi.StretchDIBits(hdc, dst_x, dst_y, w, h_px, 0, 0, w, h_px, buf, bmi_ptr, DIB_RGB_COLORS, SRCCOPY) <= 0:
                            raise RuntimeError(f"StretchDIBits failed on PDF page {page_idx + 1}.")
                        if gdi.EndPage(hdc) <= 0:
                            raise RuntimeError(f"EndPage failed on PDF page {page_idx + 1}.")
                        print(f"  Spooled page {page_idx + 1} ({step}/{len(page_indices)}, {w}x{h_px} px)")

                    if gdi.EndDoc(hdc) <= 0:
                        raise RuntimeError("EndDoc failed.")
                except Exception:
                    gdi.AbortDoc(hdc)
                    raise
            finally:
                gdi.DeleteDC(hdc)
