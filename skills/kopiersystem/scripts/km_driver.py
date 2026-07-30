"""Native Windows Konica Minolta printer driver configuration via KOBDrvAPIIF.dll.

Used automatically on Windows when the target print queue is bound to the official
KONICA MINOLTA C650iSeriesPCL driver, preserving the user's Windows driver authentication
profile while setting vendor DEVMODE options.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys

from job_config import PrintJobConfig

DRIVER_DIR = r"C:\WINDOWS\system32\spool\DRIVERS\x64\3"
KMDRV_DLL_PATH = os.path.join(DRIVER_DIR, "KOBDrvAPIIF.dll")

FID_ORIENTATION = 1
FID_PAPERSIZE = 2
FID_INTRAY = 5
FID_COPIES = 9
FID_COLLATE = 10
FID_DOUBLESIDES = 15
FID_BINDINGEDGE = 16
FID_STAPLE = 19
FID_SELECTCOLOR = 37

PAPER_IDS = {"a4": 9, "a3": 8}
TRAY_IDS = {"auto": 7, "manual": 4}
SIDES_IDS = {"1": 1, "2": 2}
STAPLE_IDS = {"none": 0, "left-corner": 3, "left-2": 5}
COLOR_IDS = {"auto": 0, "grayscale": 1}


def _load_kmdrv_dll() -> ctypes.WinDLL:
    kmdrv = ctypes.WinDLL(KMDRV_DLL_PATH)
    kmdrv.KMDrvOpenW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    kmdrv.KMDrvOpenW.restype = ctypes.c_uint64
    kmdrv.KMDrvDevModeW.argtypes = [ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    kmdrv.KMDrvDevModeW.restype = ctypes.c_int
    kmdrv.KMDrvGetStatusW.argtypes = [ctypes.c_uint64, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    kmdrv.KMDrvGetStatusW.restype = ctypes.c_int
    kmdrv.KMDrvSetStatusW.argtypes = [ctypes.c_uint64, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    kmdrv.KMDrvSetStatusW.restype = ctypes.c_int
    kmdrv.KMDrvClose.argtypes = [ctypes.c_uint64]
    kmdrv.KMDrvClose.restype = wintypes.DWORD
    return kmdrv


def supports_native_km_driver(printer: str) -> bool:
    """Return True if running on Windows and printer uses a KMDrvAPI-capable Konica Minolta driver."""
    if sys.platform != "win32" or not os.path.isfile(KMDRV_DLL_PATH):
        return False
    try:
        kmdrv = _load_kmdrv_dll()
        handle = kmdrv.KMDrvOpenW(printer, 1)
        if not handle:
            return False
        kmdrv.KMDrvClose(handle)
        return True
    except OSError:
        return False


def build_km_devmode(cfg: PrintJobConfig) -> ctypes.Array[ctypes.c_ubyte]:
    """Create a configured DEVMODEW buffer via Konica Minolta's KOBDrvAPIIF.dll."""
    if sys.platform != "win32" or not os.path.isfile(KMDRV_DLL_PATH):
        raise FileNotFoundError(f"Konica Minolta driver API DLL not available at '{KMDRV_DLL_PATH}'.")

    kmdrv = _load_kmdrv_dll()
    handle = kmdrv.KMDrvOpenW(cfg.printer, 1)
    if not handle:
        raise RuntimeError(f"Queue '{cfg.printer}' does not use the native Konica Minolta driver.")

    try:
        # Mode 2 loads the current Windows user's default DEVMODE so SafeQ/UserAuth identity is preserved.
        dm_size = kmdrv.KMDrvDevModeW(handle, None, None, 2)
        if dm_size <= 0:
            raise RuntimeError(f"KMDrvDevModeW size query failed (code {dm_size}).")

        devmode = (ctypes.c_ubyte * dm_size)()
        if kmdrv.KMDrvDevModeW(handle, devmode, None, 2) <= 0:
            raise RuntimeError("Failed to read user default DEVMODE.")
        if kmdrv.KMDrvDevModeW(handle, None, devmode, 4) <= 0:
            raise RuntimeError("Failed to load DEVMODE into KMDrvAPI session.")

        status_in = (wintypes.DWORD * 12)()
        status_out = (wintypes.DWORD * 12)()

        def apply_setting(fid: int, value: int, description: str) -> None:
            ctypes.memset(status_in, 0, ctypes.sizeof(status_in))
            if kmdrv.KMDrvGetStatusW(handle, fid, status_in, 1) <= 0:
                raise RuntimeError(f"KMDrvGetStatusW failed for {description} (fid={fid}).")
            status_in[2] = value
            if kmdrv.KMDrvSetStatusW(handle, fid, status_in, status_out, 1) != 1:
                raise RuntimeError(f"Driver rejected setting {description} (fid={fid}, val={value}).")

        apply_setting(FID_ORIENTATION, cfg.orientation, f"orientation={cfg.orientation}")
        apply_setting(FID_PAPERSIZE, PAPER_IDS[cfg.paper], f"paper={cfg.paper}")
        apply_setting(FID_INTRAY, TRAY_IDS[cfg.tray], f"tray={cfg.tray}")
        apply_setting(FID_COPIES, cfg.copies, f"copies={cfg.copies}")
        apply_setting(FID_COLLATE, 1, "collate=on")
        apply_setting(FID_DOUBLESIDES, SIDES_IDS[cfg.sides], f"sides={cfg.sides}")
        if cfg.sides == "2" or cfg.staple != "none":
            apply_setting(FID_BINDINGEDGE, cfg.binding_edge, f"binding_edge={cfg.binding_edge}")
        apply_setting(FID_STAPLE, STAPLE_IDS[cfg.staple], f"staple={cfg.staple}")
        apply_setting(FID_SELECTCOLOR, COLOR_IDS[cfg.color], f"color={cfg.color}")

        if kmdrv.KMDrvDevModeW(handle, devmode, None, 3) <= 0:
            raise RuntimeError("Failed to export configured DEVMODE from KMDrvAPI.")

        return devmode
    finally:
        kmdrv.KMDrvClose(handle)
