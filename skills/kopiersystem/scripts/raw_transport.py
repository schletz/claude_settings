"""Cross-platform raw print queue discovery and spooling (CUPS on macOS/Linux, WinSpool on Windows).

Resolves a configured SMB/IPP print queue matching KM_KOPIERSYSTEM (even when set up as a
Generic / 'Allgemeiner Drucker' without vendor drivers), submits raw PJL + PCL-XL streams,
and provides actionable setup instructions when the queue has not been configured yet.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import subprocess
import sys

TARGET_TOKEN = "KM_KOPIERSYSTEM"


class QueueNotConfiguredError(RuntimeError):
    """Raised when the target print queue cannot be found on the local system."""


class _DOC_INFO_1W(ctypes.Structure):
    _fields_ = [
        ("pDocName", wintypes.LPWSTR),
        ("pOutputFile", wintypes.LPWSTR),
        ("pDatatype", wintypes.LPWSTR),
    ]


class _PRINTER_INFO_4W(ctypes.Structure):
    _fields_ = [
        ("pPrinterName", wintypes.LPWSTR),
        ("pServerName", wintypes.LPWSTR),
        ("Attributes", wintypes.DWORD),
    ]


class RawQueueTransport:
    """Discovers OS print queues and submits raw PJL + PCL-XL spool files."""

    @classmethod
    def resolve_queue_name(cls, requested_printer: str) -> str:
        """Resolve requested_printer against installed OS print queues or raise QueueNotConfiguredError."""
        if sys.platform == "win32":
            return cls._resolve_windows_queue(requested_printer)
        return cls._resolve_cups_queue(requested_printer)

    @classmethod
    def send_raw_file(cls, queue_name: str, prn_path: str, doc_name: str) -> None:
        """Submit prn_path as an unfiltered raw print job to queue_name."""
        if sys.platform == "win32":
            cls._send_windows_raw(queue_name, prn_path, doc_name)
        else:
            cls._send_cups_raw(queue_name, prn_path, doc_name)

    @classmethod
    def _list_windows_printers(cls) -> list[str]:
        """Return names of all local and network-connected Windows print queues."""
        winspool = ctypes.WinDLL("winspool.drv")
        winspool.EnumPrintersW.argtypes = [
            wintypes.DWORD, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ]
        winspool.EnumPrintersW.restype = wintypes.BOOL

        flags = 0x00000002 | 0x00000004  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed = wintypes.DWORD(0)
        returned = wintypes.DWORD(0)
        winspool.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
        if needed.value == 0:
            return []

        buf = (ctypes.c_ubyte * needed.value)()
        if not winspool.EnumPrintersW(flags, None, 4, buf, needed.value, ctypes.byref(needed), ctypes.byref(returned)):
            return []

        info_array = (_PRINTER_INFO_4W * returned.value).from_buffer(buf)
        return [entry.pPrinterName for entry in info_array if entry.pPrinterName]

    @classmethod
    def _resolve_windows_queue(cls, requested_printer: str) -> str:
        installed = cls._list_windows_printers()
        req_lower = requested_printer.lower()

        for name in installed:
            if name.lower() == req_lower:
                return name

        # If default KM_KOPIERSYSTEM was requested, match any queue containing KM_KOPIERSYSTEM.
        if TARGET_TOKEN.lower() in req_lower:
            for name in installed:
                if TARGET_TOKEN.lower() in name.lower():
                    return name

        available_str = ", ".join(f"'{p}'" for p in installed) if installed else "(keine Drucker gefunden)"
        raise QueueNotConfiguredError(
            f"Druckwarteschlange '{requested_printer}' ist auf diesem Windows-PC nicht eingerichtet.\n"
            f"Gefundene Drucker: {available_str}\n\n"
            "Bitte richte die Warteschlange zuerst ein:\n"
            "1. Öffne Windows-Einstellungen -> Bluetooth & Geräte -> Drucker & Scanner (oder im Explorer \\\\print\\KM_KOPIERSYSTEM).\n"
            "2. Verbinde die Queue über SMB (\\\\print\\KM_KOPIERSYSTEM) oder IPP.\n"
            "3. Falls der Konica-Minolta-Treiber nicht installiert werden kann, wähle 'Allgemeiner Drucker' "
            "(z. B. Microsoft PCL6 Class Driver, Microsoft IPP Class Driver oder Generic / Text Only).\n"
            "4. Falls der Drucker unter einem anderen Namen angelegt wurde, übergib ihn per --printer \"<Name>\"."
        )

    @classmethod
    def _send_windows_raw(cls, queue_name: str, prn_path: str, doc_name: str) -> None:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
        winspool.OpenPrinterW.restype = wintypes.BOOL
        winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_DOC_INFO_1W)]
        winspool.StartDocPrinterW.restype = wintypes.DWORD
        winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
        winspool.EndDocPrinter.restype = wintypes.BOOL
        winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
        winspool.StartPagePrinter.restype = wintypes.BOOL
        winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
        winspool.EndPagePrinter.restype = wintypes.BOOL
        winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        winspool.WritePrinter.restype = wintypes.BOOL
        winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
        winspool.ClosePrinter.restype = wintypes.BOOL

        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(queue_name, ctypes.byref(handle), None):
            err = ctypes.get_last_error()
            raise RuntimeError(f"OpenPrinterW failed for '{queue_name}' (Win32 error {err}).")

        try:
            # Try RAW first (v3 drivers & SMB queues); fall back to XPS_PASS for v4 class drivers if needed.
            job_id = 0
            for datatype in ("RAW", "XPS_PASS"):
                doc_info = _DOC_INFO_1W(doc_name, None, datatype)
                job_id = winspool.StartDocPrinterW(handle, 1, ctypes.byref(doc_info))
                if job_id > 0:
                    break
                if ctypes.get_last_error() != 1804:  # ERROR_INVALID_DATATYPE
                    break

            if job_id <= 0:
                err = ctypes.get_last_error()
                raise RuntimeError(f"StartDocPrinterW failed for '{queue_name}' (Win32 error {err}).")

            try:
                winspool.StartPagePrinter(handle)
                with open(prn_path, "rb") as f:
                    while chunk := f.read(1024 * 1024):
                        written = wintypes.DWORD(0)
                        buf = ctypes.create_string_buffer(chunk, len(chunk))
                        if not winspool.WritePrinter(handle, buf, len(chunk), ctypes.byref(written)):
                            err = ctypes.get_last_error()
                            raise RuntimeError(f"WritePrinter failed (Win32 error {err}).")
                winspool.EndPagePrinter(handle)
            finally:
                winspool.EndDocPrinter(handle)

            print(f"Submitted raw job {job_id} ('{doc_name}') to Windows queue '{queue_name}'.")
        finally:
            winspool.ClosePrinter(handle)

    @classmethod
    def _list_cups_queues(cls) -> list[tuple[str, str]]:
        """Return list of (queue_name, device_uri) from CUPS via lpstat -v."""
        try:
            proc = subprocess.run(
                ["lpstat", "-v"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "LC_ALL": "C"},
                check=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("CUPS 'lpstat' command not found on this system.") from exc

        queues: list[tuple[str, str]] = []
        # Format under LC_ALL=C: "device for <queue>: <uri>"
        for line in proc.stdout.splitlines():
            match = re.match(r"^device for ([^:]+):\s*(.+)$", line.strip())
            if match:
                queues.append((match.group(1).strip(), match.group(2).strip()))
        return queues

    @classmethod
    def _resolve_cups_queue(cls, requested_printer: str) -> str:
        queues = cls._list_cups_queues()
        # Normalize Windows UNC path (e.g. \\print\KM_KOPIERSYSTEM -> KM_KOPIERSYSTEM) on macOS/Linux.
        normalized = requested_printer.replace("\\", "/").strip("/").split("/")[-1]

        for qname, _ in queues:
            if qname.lower() in (requested_printer.lower(), normalized.lower()):
                return qname

        if TARGET_TOKEN.lower() in normalized.lower():
            for qname, uri in queues:
                if TARGET_TOKEN.lower() in qname.lower() or TARGET_TOKEN.lower() in uri.lower():
                    return qname

        available_str = ", ".join(f"'{q}' ({u})" for q, u in queues) if queues else "(keine CUPS-Drucker eingerichtet)"
        platform_label = "macOS" if sys.platform == "darwin" else "Linux"
        raise QueueNotConfiguredError(
            f"Druckwarteschlange '{normalized}' ist unter {platform_label} nicht eingerichtet.\n"
            f"Gefundene CUPS-Drucker: {available_str}\n\n"
            "Bitte richte die Warteschlange zuerst ein:\n"
            "1. Öffne Systemeinstellungen -> Drucker & Scanner -> Drucker, Scanner oder Fax hinzufügen.\n"
            "2. Binde KM_KOPIERSYSTEM über SMB (smb://print/KM_KOPIERSYSTEM) oder IPP ein.\n"
            "3. Wähle bei 'Verwenden' -> 'Allgemeiner Drucker' (Allgemeiner PostScript- oder PCL-Drucker).\n"
            "4. Hinterlege beim ersten Verbinden deine Schul-/SafeQ-Zugangsdaten im Schlüsselbund.\n"
            "5. Falls der Drucker unter einem anderen Namen angelegt wurde, übergib ihn per --printer \"<Name>\"."
        )

    @classmethod
    def _send_cups_raw(cls, queue_name: str, prn_path: str, doc_name: str) -> None:
        proc = subprocess.run(
            ["lp", "-d", queue_name, "-t", doc_name, "-o", "raw", prn_path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"CUPS 'lp -o raw' failed for queue '{queue_name}': {err_msg}")
        out_msg = proc.stdout.strip()
        print(f"Submitted raw job ('{doc_name}') to CUPS queue '{queue_name}': {out_msg}")
