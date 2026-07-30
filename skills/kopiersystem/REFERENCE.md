# kopiersystem — Agent Reference

Scope: complete internal reference for the `kopiersystem` skill (`SKILL.md` and `scripts/*.py`).
All relative paths are relative to the skill root `kopiersystem/`.
Units: device pixels (`px`) at `600 DPI` unless noted, PDF points (`1 pt = 1/72 in`), millimeters (`mm`), little-endian byte order in Win32 structs and PCL-XL numeric tags.
Code and identifiers are in English; user-facing setup guidance in `QueueNotConfiguredError` and `SKILL.md` is in German.
Read the diagrams first.

## Purpose

- Prints one or more PDF files to the Konica Minolta bizhub C650i / YSoft SafeQ network queue (`KM_KOPIERSYSTEM`) on Windows, macOS, and Linux.
- Supports all required workloads with identical finishing behavior on both backends: 1-sided/2-sided printing, A4 and A3 Landscape (automatically flipping on the short 297 mm edge in Landscape), Auto tray or manual bypass (`Stapelblattanlage`), left-corner or 2-point left stapling, and Grayscale or Auto-Color.
- Uses the native Windows Konica Minolta driver (`KOBDrvAPIIF.dll` + Win32 GDI) when the target queue is bound to `KONICA MINOLTA C650iSeriesPCL`, and falls back transparently to a pure-Python PJL + PCL-XL 2.1 generator submitted as a raw job via WinSpool (`RAW` / `XPS_PASS`) or CUPS (`lp -o raw`).
- Detects missing print queues across Windows and CUPS (`exit code 2`) and outputs step-by-step instructions to connect `KM_KOPIERSYSTEM` via SMB or IPP as a generic printer (`Allgemeiner Drucker`).

## Diagrams

Legend for class and module diagrams: solid arrow (`-->`) = holds an instance attribute; dashed arrow (`..>`) = imports, instantiates, or calls; triangle (`--|>`) = inherits.

![For human readers only; the PlantUML source below holds the same content](docs/architecture.svg)

```plantuml
@startuml architecture
title kopiersystem — Module & Class Dependencies

package "CLI Entry" {
  class "print_pdf.py" as PrintPdf <<script>> {
    Parses CLI flags, selects native or raw
    backend, and orchestrates per-PDF jobs.
  }
}

package "Native Windows Backend" {
  class "km_driver.py" as KmDriver <<module>> {
    Configures proprietary DEVMODEW bytes
    via Konica Minolta KOBDrvAPIIF.dll.
  }

  class GdiPdfSpooler {
    Rasterizes PDF pages via PyMuPDF into
    8-bit gray or 32-bit BGRA GDI bitmaps.
  }
}

package "Driverless Cross-Platform Backend" {
  class KmPclXlBuilder {
    Emits PJL finishing headers and PCL-XL 2.1
    pages wrapping baseline SOF0 JPEGs.
  }

  class RawQueueTransport {
    Resolves WinSpool or CUPS queues and
    submits unfiltered raw spool files.
  }

  class QueueNotConfiguredError {
    Carries localized SMB/IPP generic-printer
    setup instructions for exit code 2.
  }
}

package "Shared Domain Config" {
  class PrintJobConfig <<dataclass>> {
    Immutable job parameters shared across
    native GDI and driverless PCL-XL paths.
  }
}

PrintPdf ..> KmDriver : supports_native_km_driver\nbuild_km_devmode
PrintPdf ..> GdiPdfSpooler : spool_document
PrintPdf ..> KmPclXlBuilder : build_spool_file
PrintPdf ..> RawQueueTransport : resolve_queue_name\nsend_raw_file
PrintPdf ..> PrintJobConfig : builds

KmDriver ..> PrintJobConfig : reads
KmPclXlBuilder --> PrintJobConfig : _cfg
RawQueueTransport ..> QueueNotConfiguredError : raises
@enduml
```

![For human readers only; the PlantUML source below holds the same content](docs/dispatch_flow.svg)

```plantuml
@startuml dispatch_flow
title kopiersystem — Queue Resolution, Rendering & Spooling Flow

start
:Parse CLI arguments and validate PDF paths;

if (~--dry-run set AND ~--backend == raw?) then (yes)
  :Skip OS queue lookup;
else (no)
  if (OS == win32?) then (Windows)
    :Enumerate local + network printers\nvia winspool EnumPrintersW;
  else (macOS / Linux)
    :Run LC_ALL=C lpstat -v and match\nqueue name or SMB/IPP URI;
  endif

  if (Matching queue found?) then (no)
    :Print QueueNotConfiguredError with\n'Allgemeiner Drucker' SMB/IPP steps;
    stop
  endif
endif

:Determine backend: native if ~--backend in auto/native
and KMDrvOpenW succeeds on resolved queue, else raw;

while (For each input PDF) is (next PDF)
  :Detect orientation from page 0 if ~--orientation == auto;
  :Resolve physical binding edge (BIND_LEFT=14 or BIND_TOP=17);
  :Parse 1-based ~--pages into 0-based page_indices;

  if (use_native?) then (Native Windows KM Driver)
    :Load user default DEVMODEW (mode 2),\napply feature IDs via KMDrvSetStatusW,\nexport DEVMODEW (mode 3);
    :Open printer HDC via gdi32 CreateDCW;
    :For each page: rotate 90 deg on axis mismatch,\nrender 8-bit gray or 32-bit BGRA via PyMuPDF,\nStretchDIBits at (-off_x,-off_y) or centered fit;
  else (Driverless PJL + PCL-XL 2.1)
    :Write @PJL SET header (USERNAME, DUPLEX,\nBINDING, FINISH, MEDIASOURCE, DRIVERCOLORSELECT);
    :Write PCL-XL 2.1 BeginSession + OpenDataSource;
    :For each page: rotate 90 deg on axis mismatch,\ncrop 100 px margin (1:1) or fit printable area,\nencode Baseline SOF0 JPEG via Pillow,\nwrap in BeginPage..BeginImage..ReadImage..EndPage;
    :Write CloseDataSource + EndSession + @PJL EOJ;
    if (~--dry-run?) then (no)
      if (OS == win32?) then (Windows)
        :StartDocPrinterW (RAW, fallback XPS_PASS)\nand stream 1 MiB chunks via WritePrinter;
      else (macOS / Linux)
        :Invoke lp -d <queue> -t <doc> -o raw <temp.prn>;
      endif
    endif
  endif

  if (~--dry-run?) then (yes)
    :Summarize emitted @PJL SET lines from .prn;
  endif
endwhile (done)

stop
@enduml
```

## Contracts and file formats

### Directory layout

| Path | Writer / Owner | Content |
| --- | --- | --- |
| `SKILL.md` | static | Agent-facing skill prompt and CLI usage examples (German). |
| `REFERENCE.md` | `document-software` | Internal architecture, binary contracts, and extension guide for agents. |
| `docs/*.svg` | `render_diagrams.py` | Rendered SVG diagrams embedded in `REFERENCE.md` for human readers. |
| `scripts/print_pdf.py` | static | CLI entry point and backend dispatcher. |
| `scripts/job_config.py` | static | `PrintJobConfig` dataclass, duplex binding-edge resolver, page-range parser. |
| `scripts/km_driver.py` | static | `ctypes` binding to Konica Minolta `KOBDrvAPIIF.dll`. |
| `scripts/gdi_spooler.py` | static | Win32 `gdi32.dll` printer DC renderer using PyMuPDF pixmaps. |
| `scripts/pclxl_builder.py` | static | Pure-Python Konica Minolta PJL + PCL-XL 2.1 stream builder. |
| `scripts/raw_transport.py` | static | WinSpool (`RAW` / `XPS_PASS`) and CUPS (`lpstat` / `lp -o raw`) transport. |

### Konica Minolta `KOBDrvAPIIF.dll` x64 ABI contract

Installed by `KONICA MINOLTA C650iSeriesPCL` at `C:\WINDOWS\system32\spool\DRIVERS\x64\3\KOBDrvAPIIF.dll` (delegating internally to `KOAXCJ_E.dll`).
**Critical ABI note:** Internal debug trace strings inside `KOBDrvAPIIF.dll` log parameters in a *different* order than the actual x64 machine prologues. Always use the verified register signatures below:

```c
UINT64 KMDrvOpenW(LPCWSTR szPrinter, DWORD dwOpenMode); // dwOpenMode = 1
int    KMDrvDevModeW(UINT64 apiId, DEVMODEW* pOut, DEVMODEW* pIn, DWORD dwMode);
int    KMDrvGetStatusW(UINT64 apiId, DWORD dwFuncID, void* pOutput, DWORD dwVer); // dwVer = 1
int    KMDrvSetStatusW(UINT64 apiId, DWORD dwFuncID, void* pInput, void* pOutput, DWORD dwMode); // dwMode = 1
int    KMDrvGetCapabilitiesW(UINT64 apiId, DWORD dwCapability, void* pOutput); // pOutput = NULL returns item count
DWORD  KMDrvClose(UINT64 apiId);
```

- **`KMDrvDevModeW` modes (`dwMode` in arg 4):**
  - `1`: driver factory default `DEVMODEW` (passing `pOut = NULL` returns `dmSize + dmDriverExtra = 9168` bytes).
  - `2`: current Windows user's default `DEVMODEW` (**must** be used so encrypted `UserAuth` / YSoft SafeQ identity stored in `HKCU\Software\KONICA MINOLTA\...` is preserved).
  - `3`: export session `DEVMODEW` into `pOut` after `KMDrvSetStatusW` mutations.
  - `4`: import `pIn` into the active `KMDrvAPI` session before mutating settings.
- **Status struct layout (`pInput` / `pOutput`):** For scalar features, `KMDrvGetStatusW` fills a 48-byte struct (`DWORD[12]`): `[0] = dwVersion (1)`, `[1] = dwSize (48)`, `[2] = param1`, `[3..] = additional params`. Always populate `status_in` via `KMDrvGetStatusW` first, overwrite `status_in[2]`, and pass to `KMDrvSetStatusW` (returns `1` on success, `0` on constraint rejection).

### Verified `KMDrvAPI` feature IDs (`dwFuncID`) and capability IDs (`dwCapability`)

| Feature | `dwFuncID` (1-based) | `dwCapability` | Verified Values (`status[2]`) |
| --- | --- | --- | --- |
| Orientation | `1` | — | `1` = Portrait, `2` = Landscape |
| Paper Size | `2` | `1` (IDs), `2` (Names) | `9` = A4, `8` = A3, `11` = A5 |
| Input Tray | `5` | `18` (IDs), `19` (Names) | `7` = Auto, `4` = Stapelblattanlage (`MANUALFEED`), `257..260` = Magazin 1..4, `1000` = Großraummagazin |
| Copies | `9` | `59` | `1..9999` |
| Collate | `10` | `60` | `0` = Off, `1` = On (required so each copy is stapled separately) |
| Print Type (Sides) | `15` | `68` | `1` = 1-sided, `2` = 2-sided, `3` = Booklet |
| Binding Edge | `16` | `70` | `14` = Left (`BINDING = LEFT`), `15` = Auto, `16` = Right, `17` = Top (`BINDING = TOP`) |
| Staple | `19` | `73` | `0` = Off, `3` = Linke Ecke (Auto) (`LEFT1POINT`), `9` = Linke Ecke (0°), `4` = Rechte Ecke (Auto), `10` = Rechte Ecke (0°), `5` = 2 Positionen (L) (`ANY2POINT`), `6` = 2 Positionen (R), `7` = 2 Positionen (O) |
| Hole Punch | `20` | `74` | `0` = Off (currently unused; query `dwCapability=74` when extending) |
| Folding | `21` | `75` | `0` = Off (currently unused; query `dwCapability=75` when extending) |
| Center Staple | `22` | `76` | `0` = Off |
| Select Color | `37` | `111` | `0` = Auto-Color (`PLANESINUSE = 3`), `1` = Grayscale (`PLANESINUSE = 1`) |
| Toner Save | `45` | `120` | `0` = Off, `1` = On |

### Konica Minolta PJL + PCL-XL 2.1 binary stream format

Both the native KM Windows driver and `KmPclXlBuilder` produce an identical job structure:

```text
\x1b%-12345X@PJL JOB\r\n
@PJL COMMENT\r\n
@PJL SET USERNAME = "<SafeQ-User>"\r\n
...
@PJL SET PLANESINUSE = 1|3\r\n
@PJL SET DRIVERCOLORSELECT = GRAYSCALE|COLOR\r\n
@PJL SET ORIENTATION = PORTRAIT|LANDSCAPE\r\n
@PJL SET PAPER = A4|A3\r\n
@PJL SET MEDIASOURCE = AUTO|MANUALFEED\r\n
@PJL SET BINDING = LEFT|TOP\r\n
@PJL SET DUPLEX = ON|OFF\r\n
@PJL SET FINISH = NONE|LEFT1POINT|ANY2POINT\r\n
...
@PJL ENTER LANGUAGE = PCLXL\r\n
) HP-PCL XL;2;1;\n
<BeginSession 0x41: UnitsPerMeasure=(600,600), Measure=eInch, ErrorReport=eErrorPage>
<OpenDataSource 0x48: SourceType=0, DataOrg=eBinaryLowByteFirst>
  [Per page:]
  <BeginPage 0x43: MediaSource(0x26)=1|2, Orientation(0x28)=0|1, MediaSize(0x25)=2|5>
  <SetPageOrigin(100,100), SetPageScale(1.0,1.0), SetClipToPage, ROP3=0xCC, ClipRect(0,0,W,H)>
  <SetColorSpace 0x6A: eRGB(2) direct | eGray(1) with 256-byte identity LUT [0x00..0xFF]>
  <SetCursor(cx,cy), BeginImage 0xB0, ReadImage 0xB1 (CompressMode=2 eJPEGCompression)>
  \xFA <uint32_le jpeg_byte_length> <Baseline DCT SOF0 JFIF bytes FF D8 ... FF D9>
  <EndImage 0xB2, MediaCopies(0x31)=1, EndPage 0x44>
<CloseDataSource 0x49, EndSession 0x42>
\x1b%-12345X@PJL EOJ\r\n\x1b%-12345X
```

**PCL-XL RIP invariants:**
- **Baseline JPEG only:** Embedded JPEGs must contain marker `SOF0` (`0xFFC0`, `progressive=False`, `4:2:0` subsampling for RGB or 1-component for Gray). PyMuPDF's built-in `Pixmap.tobytes("jpeg")` emits Progressive DCT (`SOF2 = 0xFFC2`), which hardware PCL-XL RIPs reject; always encode via `Pixmap.pil_tobytes(format="JPEG", quality=92, progressive=False, subsampling=2)`.
- **No page-level duplex opcodes:** Do not emit PCL-XL `DuplexPageMode (0x35)` or `SimplexPageMode (0x36)` before `BeginPage (0x43)` (Ghostscript's `pxlmono` emits `SimplexPageMode` last by default, overriding `@PJL SET DUPLEX = ON`). Duplexing and binding are controlled solely via PJL, matching the native KM driver.
- **600 DPI printable canvas:** Hardware unprintable margin is `MARGIN_PX = 100` (`4.23 mm`) on all four edges. Physical sizes: A4 = `4960×7014 px` (printable `4760×6814`), A3 = `7014×9920 px` (printable `6814×9720`).

### OS print queue & SafeQ contract

- **YSoft SafeQ identity:** On domain-joined Windows machines, SMB authentication to `\\print` supplies the user identity and `@PJL SET USERNAME` matches it. On private macOS or BYOD Windows machines, the SMB/IPP queue stores domain credentials in macOS Keychain / Windows Credential Manager, while `--user` overrides `@PJL SET USERNAME` if the local OS login name differs from the SafeQ account name.
- **CUPS raw bypass:** `lp -d <queue> -t <title> -o raw <file>` sets `application/vnd.cups-raw`, bypassing local CUPS PPD filters so a queue configured as a generic PostScript or PCL printer forwards the `PJL + PCL-XL` bytes unmodified.
- **Windows v3 vs. v4 raw datatype:** `StartDocPrinterW` uses datatype `"RAW"` on v3 drivers and SMB queues; if a local Windows v4 class driver (e.g. *Microsoft IPP Class Driver*) rejects `"RAW"` with `ERROR_INVALID_DATATYPE (1804)`, `RawQueueTransport` automatically retries with `"XPS_PASS"`.

## Command line

Entry point:

```bash
python scripts/print_pdf.py <pdf_files...> [options]
```

| Option | Choices / Type | Default | Notes |
| --- | --- | --- | --- |
| `--printer` | string | `\\print\KM_KOPIERSYSTEM` (Win) / `KM_KOPIERSYSTEM` (POSIX) | Matched case-insensitively; POSIX also matches `KM_KOPIERSYSTEM` substrings in `lpstat -v` URIs. |
| `--paper` | `a4`, `a3` | `a4` | Selects physical media size. |
| `--orientation` | `auto`, `portrait`, `landscape` | `auto` | `auto` inspects page 0 (`width > height` → Landscape). |
| `--sides` | `1`, `2` | `2` | `1` = Simplex, `2` = Duplex. |
| `--flip` | `auto`, `long-edge`, `short-edge` | `auto` | `auto` → `BIND_LEFT (14)` for both Portrait (long-edge) and Landscape (short-edge). |
| `--tray` | `auto`, `manual` | `auto` | `manual` selects `Stapelblattanlage` (`MANUALFEED`). |
| `--staple` | `none`, `left-corner`, `left-2` | `none` | `left-corner` = 1 staple top-left; `left-2` = 2 staples on left edge. |
| `--color` | `grayscale`, `auto` | `grayscale` | Controls both PJL color planes (`1` vs `3`) and rasterizer color space. |
| `--copies` | `int >= 1` | `1` | Job-level collated copies (`@PJL SET QTY`). |
| `--scale` | `auto`, `actual`, `fit` | `auto` | `auto` uses 100% `actual` if page matches paper within `5 mm`, else proportional `fit`. |
| `--pages` | string | all pages | 1-based ranges/lists, e.g. `1-4` or `1,3,5-6`. |
| `--user` | string | `getpass.getuser()` | Overrides `@PJL SET USERNAME` in `raw` backend. |
| `--backend` | `auto`, `native`, `raw` | `auto` | `auto` picks `native` iff Windows + `KMDrvOpenW` succeeds on resolved queue. |
| `--dry-run` | path (`.prn`) | `None` | Writes spool stream to disk without printing and prints verified `@PJL SET` lines. |

**Exit codes:** `0` = job spooled (or dry-run written); `1` = invalid arguments, missing PDF/dependency, or driver/spooler failure; `2` = `QueueNotConfiguredError` (queue missing on host).

**Dependencies:** Python ≥ 3.10, `pymupdf` (`pip install pymupdf`), `pillow` (`pip install pillow`); CUPS (`lpstat`, `lp`) on macOS/Linux; `winspool.drv` (and optionally `gdi32.dll` + `KOBDrvAPIIF.dll`) on Windows.

## API

### print_pdf.py

Skips OS queue lookup only when both `--dry-run` and `--backend raw` are active, allowing completely offline `.prn` generation and testing on machines without any configured printers. `gdi_spooler` is imported lazily inside `run_native_backend` so POSIX platforms never load Win32 GDI definitions.

| Field | Meaning |
| --- | --- |
| `DEFAULT_PRINTER` | `'\\\\print\\KM_KOPIERSYSTEM'` on `win32`, `'KM_KOPIERSYSTEM'` elsewhere |

| Function | Summary |
| --- | --- |
| `detect_pdf_info(pdf_path) -> tuple[int, int]` | Returns `(ORIENT_LANDSCAPE \| ORIENT_PORTRAIT, page_count)` from page 0 `rect`. |
| `run_native_backend(pdf_abs, page_indices, cfg, dry_path)` | Builds `DEVMODEW` via `km_driver`, logs `dmDuplex` (`offset 94`), and spools via `GdiPdfSpooler`. |
| `run_raw_backend(pdf_abs, page_indices, cfg, dry_path)` | Generates a `.prn` file via `KmPclXlBuilder` and sends it through `RawQueueTransport` (removing temp file in `finally`). |
| `summarize_pjl(prn_path)` | Reads first `4096 B` of a dry-run `.prn` and prints the 11 primary `@PJL SET` headers. |

### PrintJobConfig & helpers (job_config.py)

 Konica Minolta defines `BINDINGEDGE` by the *physical edge as viewed*, not by long/short paper axis: `BIND_LEFT (14)` is the `297 mm` long edge in A4 Portrait (`dmDuplex = 2`) and the `297 mm` **short** edge in A3 Landscape (`dmDuplex = 3`). Consequently, `--flip auto` maps to `BIND_LEFT` in both orientations.

| Field / Constant | Meaning |
| --- | --- |
| `ORIENT_PORTRAIT = 1`, `ORIENT_LANDSCAPE = 2` | Match both Win32 `DMORIENT_*` and `KMDrvAPI` `FID_ORIENTATION` |
| `BIND_LEFT = 14`, `BIND_TOP = 17` | `KMDrvAPI` `FID_BINDINGEDGE` values for physical left vs. top edge |
| `PrintJobConfig` | Frozen dataclass: `printer, paper, orientation, sides, binding_edge, tray, staple, color, copies, scale, username` |

| Function | Summary |
| --- | --- |
| `resolve_binding_edge(orientation, flip, staple) -> int` | Maps `(orientation, flip)` to `BIND_LEFT` or `BIND_TOP`; raises `ValueError` on `left-2` + Landscape `long-edge` conflict. |
| `parse_page_range(spec, total_pages) -> list[int]` | Parses 1-based comma/hyphen specs into validated 0-based page index list. |

### km_driver.py

Mutation order inside `build_km_devmode` is mandatory: paper geometry (`FID_ORIENTATION`, `FID_PAPERSIZE`) and tray (`FID_INTRAY`) **must** be applied before `FID_DOUBLESIDES`, `FID_BINDINGEDGE`, and `FID_STAPLE`, because the KM driver validates stapling/duplex against the currently active paper size and tray.

| Field | Meaning |
| --- | --- |
| `KMDRV_DLL_PATH` | `C:\WINDOWS\system32\spool\DRIVERS\x64\3\KOBDrvAPIIF.dll` |
| `FID_*` | 1-based `KMDrvAPI` function IDs (`1, 2, 5, 9, 10, 15, 16, 19, 37`) |
| `PAPER_IDS`, `TRAY_IDS`, `SIDES_IDS`, `STAPLE_IDS`, `COLOR_IDS` | CLI choice string → `KMDrvAPI` `DWORD` value maps |

| Function | Summary |
| --- | --- |
| `supports_native_km_driver(printer) -> bool` | Returns `True` iff on `win32`, `KOBDrvAPIIF.dll` exists, and `KMDrvOpenW(printer, 1)` returns a non-zero handle. |
| `build_km_devmode(cfg) -> Array[c_ubyte]` | Loads user `DEVMODEW` (mode 2), mutates all 9 features via `KMDrvSetStatusW`, and exports updated `DEVMODEW` (mode 3). |

### GdiPdfSpooler (gdi_spooler.py)

On a Win32 printer DC, coordinate `(0, 0)` corresponds to `(PHYSICALOFFSETX, PHYSICALOFFSETY)` (`(100, 100) px` = `4.23 mm` inset from physical paper corner). To print a matching-size PDF at exact 100% scale without shifting content `4.23 mm` right/down, `_compute_render_plan` blits the full-page pixmap at `(-off_x, -off_y)`. For color jobs, 32-bit RGBA pixmaps are rendered (`w * 4` is inherently 4-byte scanline-aligned) and `R`/`B` channels are swapped in-place via C-speed `bytearray` slice assignment (`bgra[0::4]`, `bgra[2::4]`).

| Method | Summary |
| --- | --- |
| `GdiPdfSpooler(printer, devmode)` | Binds `gdi32.dll` signatures and stores target queue + configured `DEVMODEW`. |
| `spool_document(pdf_path, page_indices, use_color, scale_mode, dry_run_path)` | Opens printer `HDC` (writing to `dry_run_path` via `DOCINFOW.lpszOutput` if set), renders each page at native DC DPI, and calls `StretchDIBits` inside `StartDocW`..`EndDoc` (`AbortDoc` on exception). |

### KmPclXlBuilder (pclxl_builder.py)

In PCL-XL 2.1, `SetPageOrigin(100, 100)` shifts `(0, 0)` inside the page canvas to the printable origin and clips negative coordinates. Therefore, for 100% `actual` scale, `_render_page_jpeg` renders the full physical page at `600 DPI` and crops `MARGIN_PX (100 px)` off the edges so `(0, 0)` in PCL-XL aligns to the exact millimeter with `(-off_x, -off_y)` in GDI. When `scale_mode` triggers `fit` (e.g. enlarging an A4 PDF onto A3), PyMuPDF rasterizes directly at `Matrix(600/72 * scale_factor)` so vector fonts and SVG diagrams scale losslessly before JPEG compression.

| Field | Meaning |
| --- | --- |
| `DPI = 600`, `MARGIN_PX = 100` | Native resolution and `4.23 mm` hardware margin |
| `PAPER_DIMENSIONS_600DPI` | `'a4': (4960, 7014)`, `'a3': (7014, 9920)` physical pixels `(short, long)` |
| `PCLXL_MEDIA_SIZE`, `PCLXL_MEDIA_SOURCE`, `PJL_FINISH_MAP` | PCL-XL `BeginPage` enum bytes and PJL `FINISH` strings |

| Method | Summary |
| --- | --- |
| `KmPclXlBuilder(cfg)` | Stores `PrintJobConfig` for PJL + PCL-XL generation. |
| `build_spool_file(pdf_path, page_indices, output_prn_path)` | Writes PJL header, PCL-XL session header, per-page Baseline SOF0 JPEG blocks, and PJL EOJ trailer to `output_prn_path`. |

### RawQueueTransport & QueueNotConfiguredError (raw_transport.py)

Normalizes Windows UNC paths (`\\print\KM_KOPIERSYSTEM` → `KM_KOPIERSYSTEM`) on POSIX and runs `lpstat -v` under `LC_ALL=C` so regex parsing (`^device for ([^:]+):\s*(.+)$`) never breaks on German or Russian macOS locales.

| Method | Summary |
| --- | --- |
| `resolve_queue_name(requested_printer) -> str` | Matches installed WinSpool or CUPS queue (falling back to substring match on `KM_KOPIERSYSTEM` in queue name or URI); raises `QueueNotConfiguredError` if absent. |
| `send_raw_file(queue_name, prn_path, doc_name)` | Streams `prn_path` in `1 MiB` chunks via WinSpool (`RAW` → `XPS_PASS`) on Windows or executes `lp -d <queue> -t <doc> -o raw` on POSIX. |

## Errors

| Situation | Behavior |
| --- | --- |
| Target queue not configured in Windows or CUPS | `RawQueueTransport.resolve_queue_name` raises `QueueNotConfiguredError`; `print_pdf.py` prints available local printers plus OS-specific SMB/IPP `Allgemeiner Drucker` setup instructions to `stderr` and exits with code `2`. |
| Windows queue uses a v4 Class Driver (*Microsoft IPP / PCL6 Class Driver*) | `supports_native_km_driver` returns `False` (`KMDrvOpenW` returns `0`); `--backend auto` selects `raw`, and `_send_windows_raw` retries `StartDocPrinterW` with `"XPS_PASS"` if `"RAW"` fails with Win32 error `1804`. |
| `--staple left-2` combined with `--orientation landscape --flip long-edge` | `resolve_binding_edge` raises `ValueError` (exit code `1`) because 2-point left stapling cannot combine with top-edge binding. |
| Exception mid-job during GDI page rendering | `GdiPdfSpooler.spool_document` calls `gdi32.AbortDoc(hdc)` before re-raising so a half-rendered document is never released in SafeQ. |
| `pymupdf` or `pillow` missing | `print_pdf.py` exits immediately with code `1` and `pip install pymupdf pillow` on `stderr`. |

## Pitfalls

- **Dual-backend parity:** Every new workload option must be wired in **both** `km_driver.py` (`KMDrvSetStatusW` `FID_*` table) and `pclxl_builder.py` (`_build_pjl_header` and, if media-related, `_build_page_block` `BeginPage` attributes). Updating only one backend causes silent divergence between Windows PCs with the KM driver and macOS / driverless Windows PCs.
- **Orientation byte offset between Win32/KMDrvAPI and PCL-XL:** `ORIENT_PORTRAIT` / `ORIENT_LANDSCAPE` are `1` / `2` in `job_config.py` and `km_driver.py`, whereas the PCL-XL `BeginPage` `Orientation (0x28)` attribute is `0` (`ePortraitOrientation`) / `1` (`eLandscapeOrientation`).
- **Never replace `pil_tobytes(..., progressive=False)` with `Pixmap.tobytes("jpeg")`:** MuPDF's native JPEG writer outputs Progressive DCT (`0xFFC2`), which renders fine in desktop viewers but fails on Konica Minolta's hardware PCL-XL interpreter.
- **Remote `CreateDCW` latency on SMB queues:** Calling `gdi32.CreateDCW("WINSPOOL", "\\\\print\\KM_KOPIERSYSTEM", ...)` over SMB takes ~10–15 s per call due to driver RPC negotiation with `\\print`. Reuse a single `HDC` per document and prefer `--backend raw --dry-run` for fast (~1 s) local PJL/PCL-XL verification.

## Extension recipes

### Adding a new finishing option (e.g., Hole Punch / Lochung or Folding)

1. **Discover exact KM constants (on a Windows PC with the KM driver):** Query `KMDrvGetCapabilitiesW(handle, cid, buf)` (`cid = 74` for Hole Punch, `cid = 75` for Folding), then run `print_pdf.py --backend native --dry-run test.prn` after setting `FID_HOLEPUNCH = 20` (or `FID_FOLDING = 21`) via `KMDrvSetStatusW` to capture the exact `@PJL SET PUNCH = ...` / `@PJL SET FOLDING = ...` string emitted by the driver.
2. **`scripts/job_config.py`:** Add the field to `PrintJobConfig` and validate incompatible combinations (e.g. punch edge vs. binding edge) in `resolve_binding_edge` or a companion validator.
3. **`scripts/km_driver.py`:** Add `FID_HOLEPUNCH = 20` and its option map, and call `apply_setting` *after* `FID_BINDINGEDGE` in `build_km_devmode`.
4. **`scripts/pclxl_builder.py`:** Map the new option onto `@PJL SET PUNCH = ...` in `_build_pjl_header`.
5. **`scripts/print_pdf.py` & `SKILL.md`:** Add the CLI flag to `build_parser()`, include the PJL key in `summarize_pjl()`, and document the option in `SKILL.md`.

### Adding explicit paper trays (`Magazin 1..4` or `Großraummagazin`)

1. **`scripts/km_driver.py`:** Extend `TRAY_IDS` with `'tray1': 257`, `'tray2': 258`, `'tray3': 259`, `'tray4': 260`, `'lct': 1000`.
2. **`scripts/pclxl_builder.py`:** Run one native `--dry-run` per tray to confirm the exact `@PJL SET MEDIASOURCE` name (`TRAY1`..`TRAY4`, `LCT`) and PCL-XL `MediaSource (0x26)` enum byte (`eUpperCassette = 4`, etc.), then extend `PCLXL_MEDIA_SOURCE` and `_build_pjl_header`.
3. **`scripts/print_pdf.py` & `SKILL.md`:** Add the new choices to `--tray`.

### Adding a new paper size (e.g., `A5`)

1. **`scripts/km_driver.py`:** Add `'a5': 11` (`DMPAPER_A5`) to `PAPER_IDS`.
2. **`scripts/pclxl_builder.py`:** Add `'a5': (3496, 4960)` (`148 × 210 mm` at `600 DPI`) to `PAPER_DIMENSIONS_600DPI`, `'a5': 16` (`eA5Paper` — verify via native dry-run) to `PCLXL_MEDIA_SIZE`, and `"M,1480,2100"` to `CUSTOMPAPER0` in `_build_pjl_header`, plus `@PJL SET PAPER = A5`.
3. **`scripts/print_pdf.py` & `SKILL.md`:** Add `'a5'` to `--paper` choices.
