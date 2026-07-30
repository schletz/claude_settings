---
name: kopiersystem
description: Druckt Dokumente (PDF sowie vorab nach PDF exportierte Office- oder AsciiDoc-Dateien) unter Windows, macOS und Linux auf dem Konica-Minolta-Kopiersystem (`KM_KOPIERSYSTEM`, SafeQ-Queue) – sowohl mit installiertem Konica-Minolta-Treiber als auch treiberlos über eine als „Allgemeiner Drucker“ (SMB/IPP) eingerichtete Queue – inklusive Finisher- und Einzugsoptionen (1-seitig/2-seitig, A4/A3-Querformat mit Drehung an der kurzen Seite, Magazin Auto oder Stapelblattanlage/manueller Einzug, Heftung Linke Ecke oder 2 Positionen links, Auto-Farbe oder Graustufen). Nutze diesen Skill immer, wenn der Nutzer etwas ausdrucken oder an den Drucker / das Kopiersystem / `KM_KOPIERSYSTEM` schicken will.
---

# Drucken auf dem Konica-Minolta-Kopiersystem

Relative Pfade wie `scripts/…` beziehen sich auf das Verzeichnis dieses Skills, nicht auf das Arbeitsverzeichnis des Users.

## Funktionsweise (mit und ohne Hersteller-Treiber, Windows / macOS / Linux)

[scripts/print_pdf.py](scripts/print_pdf.py) wählt automatisch (`--backend auto`) den passenden Druckpfad:

1. **Windows mit installiertem Konica-Minolta-Treiber (`native`):** Konfiguriert den proprietären `DEVMODE` über die Treiber-DLL (`KOBDrvAPIIF.dll`), übernimmt das hinterlegte SafeQ-Profil und rendert jede Seite über PyMuPDF + Win32 GDI in 600 DPI.
2. **macOS, Linux & Windows-PCs ohne Hersteller-Treiber (`raw`):** Erzeugt in reinem Python (`KmPclXlBuilder` mit PyMuPDF + Pillow Baseline-JPEG) einen vollwertigen **Konica-Minolta-PJL + PCL-XL-2.1-Datenstrom** inklusive aller Finisher- und Einzugsbefehle (`DUPLEX`, `BINDING`, `FINISH`, `MEDIASOURCE`, `DRIVERCOLORSELECT`, `USERNAME`) und übergibt ihn ungefiltert (`lp -o raw` unter CUPS bzw. `RAW`/`XPS_PASS` unter WinSpool) an die als **„Allgemeiner Drucker“** über SMB oder IPP verbundene Queue.

Standard-Bordmittel (`Out-Printer`, generische PPD-/IPP-Treiber ohne eigenen PJL-Header) kennen die herstellerspezifischen Finisher-Kommandos nicht — ohne diesen Stream gingen Heftung, Stapelblattanlage und Graustufen-Umschaltung verloren.

## Fehlende Warteschlange behandeln

Ist `KM_KOPIERSYSTEM` auf dem Rechner noch nicht eingerichtet, beendet sich das Skript mit Exit-Code `2` und gibt die gefundenen lokalen Drucker sowie eine Einrichtungsanleitung aus. In diesem Fall:

- Prüfe anhand der ausgegebenen Druckerliste, ob die Queue nur unter einem abweichenden Namen angelegt wurde (dann mit `--printer "<Name>"` erneut aufrufen).
- Existiert keine passende Queue, informiere den User, `KM_KOPIERSYSTEM` zuerst über **SMB** (`\\print\KM_KOPIERSYSTEM` bzw. `smb://print/KM_KOPIERSYSTEM`) oder **IPP** einzubinden und als Treiber **„Allgemeiner Drucker“** (macOS: *Allgemeiner PostScript-* oder *PCL-Drucker*; Windows ohne KM-Treiber: *Microsoft PCL6 Class Driver*, *Microsoft IPP Class Driver* oder *Generic / Text Only*) zu wählen sowie die Schul-/SafeQ-Zugangsdaten zu hinterlegen.
- Auf privaten Geräten (macOS/BYOD-Windows), deren lokaler Benutzername vom Schul-/SafeQ-Konto abweicht, den SafeQ-Benutzernamen mit `--user "<SafeQ-Login>"` übergeben (sonst wird der lokale Login-Name in `@PJL SET USERNAME` eingetragen).

## Nicht-PDF-Formate vorab nach PDF exportieren

Das Skript nimmt ausschließlich PDF-Dateien entgegen, damit Schriften, Ränder, Diagramme und Seitenumbrüche vor dem Druck feststehen:

- **Word, Excel, PowerPoint (`.docx`, `.xlsx`, `.pptx`):** unter Windows über die lokalen Microsoft-Office-COM-Objekte (unter macOS/Linux z. B. per LibreOffice headless) vorab als PDF exportieren.
- **AsciiDoc (`.adoc`):** vorab über den Skill `asciidoc` als PDF erzeugen.

## Aufruf

```
python "<skill-dir>/scripts/print_pdf.py" "<datei1.pdf>" ["<datei2.pdf>"] [Optionen]
```

Mehrere PDF-Dateien können in einem einzigen Aufruf übergeben werden (keine Shell-Schleifen nötig).

### Optionen und Workloads

| Option | Werte | Standard | Bedeutung und Zweck |
|---|---|---|---|
| `--paper` | `a4`, `a3` | `a4` | Papierformat A4 (210×297 mm) oder A3 (297×420 mm). |
| `--orientation` | `auto`, `portrait`, `landscape` | `auto` | `auto` erkennt Hoch-/Querformat aus der ersten PDF-Seite. Für A3-Querformat explizit `--paper a3 --orientation landscape` setzen, falls ein Hochformat-PDF auf A3 quer skaliert werden soll. |
| `--sides` | `1`, `2` | `2` | `1` = 1-seitig (Simplex), `2` = 2-seitig (Duplex). |
| `--flip` | `auto`, `long-edge`, `short-edge` | `auto` | Wendekante bei 2-seitigem Druck. `auto` wählt bei Hochformat `long-edge` (lange Kante links) und **bei Querformat automatisch `short-edge`** (kurze 297-mm-Kante links, `BINDING = LEFT`), damit die Rückseite beim Umblättern von links nach rechts aufrecht steht statt auf dem Kopf. |
| `--tray` | `auto`, `manual` | `auto` | `auto` = automatische Magazinwahl, `manual` = Stapelblattanlage (manueller Einzug / Bypass). |
| `--staple` | `none`, `left-corner`, `left-2` | `none` | `none` = ohne Heftung, `left-corner` = *Linke Ecke (Auto)* (1 Klammer links oben), `left-2` = *2 Positionen (L)* (2 Klammern am linken Rand). |
| `--color` | `grayscale`, `auto` | `grayscale` | `grayscale` = Graustufen/Schwarzweiß (`PLANESINUSE = 1`), `auto` = Auto-Farbe (`PLANESINUSE = 3`). |
| `--copies` | Ganzzahl ≥ 1 | `1` | Anzahl sortierter Exemplare (jedes Exemplar wird einzeln geheftet). |
| `--pages` | z. B. `1-4` oder `1,3,5-6` | alle | Optionale 1-basierte Seitenauswahl. |
| `--scale` | `auto`, `actual`, `fit` | `auto` | `auto` druckt 1:1 in Originalgröße (100 %), wenn Seiten- und Papiermaß übereinstimmen, und skaliert proportional (`fit`), wenn z. B. A4 auf A3 vergrößert wird. |
| `--user` | SafeQ-Benutzername | OS-Login | Überschreibt `@PJL SET USERNAME` im treiberlosen Modus, falls lokaler Login ≠ SafeQ-Konto. |
| `--printer` | Queue-Name | `\\print\KM_KOPIERSYSTEM` (Win) / `KM_KOPIERSYSTEM` (macOS/Linux) | Zielwarteschlange; unter CUPS wird `KM_KOPIERSYSTEM` auch anhand der SMB-/IPP-URI automatisch gefunden. |
| `--backend` | `auto`, `native`, `raw` | `auto` | `auto` nutzt unter Windows den KM-Treiber falls vorhanden, sonst überall den treiberlosen `raw`-Modus. |
| `--dry-run` | `<pfad.prn>` | — | Schreibt den PJL-/PCL-XL-Stream lokal in eine `.prn`-Datei (ohne Versand an den Drucker) und gibt die gesetzten `@PJL SET`-Befehle aus. |

## Typische Beispiele

Prüfungsangabe / Handout (A4, 2-seitig, Graustufen, 1 Klammer linke Ecke):

```
python "<skill-dir>/scripts/print_pdf.py" "Angabe.pdf" --paper a4 --sides 2 --color grayscale --staple left-corner
```

A3-Querformat doppelseitig (dreht durch `--flip auto` automatisch an der kurzen Seite) über die Stapelblattanlage in Farbe:

```
python "<skill-dir>/scripts/print_pdf.py" "Plan_A3.pdf" --paper a3 --orientation landscape --sides 2 --tray manual --color auto
```

Druck von einem privaten MacBook mit abweichendem lokalen Benutzernamen und 2-fach-Heftung links:

```
python "<skill-dir>/scripts/print_pdf.py" "Skriptum.pdf" --sides 2 --staple left-2 --user "schletz"
```

## Entscheidungsregeln

- **„Heftung links“ ohne Präzisierung:** Für kurze Angaben/Handouts zum Umblättern `left-corner` (1 Klammer links oben) wählen, für buchartige Skripten `left-2` (2 Klammern am linken Rand). Bei „sofort drucken“ die getroffene Annahme in der Antwort nennen; sonst kurz nachfragen.
- **Trockenlauf ohne Drucker:** Mit `--backend raw --dry-run "<scratch>/test.prn"` lässt sich der treiberlose PJL-/PCL-XL-Stream selbst ohne eingerichteten Drucker lokal erzeugen und prüfen; `.prn`-Datei danach wieder löschen.

## Voraussetzungen

- Python-Pakete `pymupdf` und `pillow` (`pip install pymupdf pillow`).
- Eingerichtete Druckwarteschlange `KM_KOPIERSYSTEM` über SMB oder IPP (unter Windows wahlweise mit Konica-Minolta-Treiber oder als „Allgemeiner Drucker“; unter macOS/Linux in CUPS als „Allgemeiner Drucker“).
