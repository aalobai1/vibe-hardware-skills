---
name: bambu-print
description: Slice .stl models headlessly into print-ready .gcode.3mf files through the Bambu Studio CLI (A1 mini, A1, P1S, X1C), extract real bed preview PNGs plus time, layer count, and filament estimates, validate archives, and track revisions in a shared JSON print ledger. Use when preparing, slicing, previewing, or tracking 3D prints without hacky GUI automation.
license: MIT
compatibility: macOS (BambuStudio.app out of the box), Linux/Windows (pass --bambu-bin and --profiles-dir). Python 3.9+ stdlib only.
---

# Bambu Print (CLI Slicer + Print Ledger)

Automating the Bambu Studio desktop GUI directly is brittle. Instead, use the bundled stdlib script (`scripts/slice_bambu.py`) to run Bambu Studio's CLI headlessly in an isolated `--datadir`, repair known CLI XML quirks, validate the `.gcode.3mf`, extract the real bed preview PNGs, and record every revision in a shared JSON ledger.

---

## 1. Quick run (bundled stdlib script)

```bash
python3 scripts/slice_bambu.py \
  --stl /abs/path/01_case.stl /abs/path/02_lid.stl \
  --label case-v2 \
  --request-key case-v2 \
  --machine "Bambu Lab A1 mini 0.4 nozzle" \
  --process "0.20mm Standard @BBL A1M" \
  --filament "Bambu PLA Basic @BBL A1M" \
  --bed "Textured PEI Plate" \
  --build-volume 180
```

Add `--supports`, `--auto-orient`, or `--copies 2` as needed.

### Platform paths
- **macOS (default):** `--bambu-bin /Applications/BambuStudio.app/Contents/MacOS/BambuStudio` and `--profiles-dir /Applications/BambuStudio.app/Contents/Resources/profiles/BBL`
- **Linux:** pass your installed binary (e.g. `/usr/bin/bambu-studio` or Flatpak binary) and its bundled `resources/profiles/BBL` directory.
- **Windows:** pass `C:\Program Files\Bambu Studio\bambu-studio.exe` and `C:\Program Files\Bambu Studio\resources\profiles\BBL` (the script falls back gracefully when POSIX `fcntl` is unavailable).

Confirm the user's printer model, build volume, nozzle size, loaded filament spool, and clear plate once before slicing. Never guess filament or machine profiles.

---

## 2. How the headless CLI pipeline works (and the gotchas it handles)

If you customize or integrate the pipeline into an MCP tool, preserve all four steps in order:

### Step A: Flatten profile inheritance + inject bed & support settings
Bambu Studio's JSON profiles under `profiles/BBL/{machine,process,filament}/` use recursive `inherits` and `include` chains. Flatten each profile into standalone `machine.json`, `process.json`, and `filament.json` files inside the job folder, setting:
- `machine.json`: `"curr_bed_type": "<bed type>"` (e.g. `"Textured PEI Plate"`)
- `process.json`: `"enable_support": "1"` or `"0"`

### Step B: Pass 1 — Arrange & slice in an isolated `--datadir`
Always pass a per-job `--datadir` so headless slicing never corrupts an open Bambu Studio GUI session. Pass multiple STLs as separate arguments, and pass **one copy count per input STL** to `--clone-objects` (e.g. `"1,1"` for two STLs, `"2,2"` for two copies of each):

```bash
BambuStudio \
  --datadir "$JOB_DIR/slicer-data" \
  --debug 3 \
  --load-settings "$JOB_DIR/machine.json;$JOB_DIR/process.json" \
  --load-filaments "$JOB_DIR/filament.json" \
  --orient 0 \
  --arrange 1 \
  --allow-rotations \
  --avoid-extrusion-cali-region \
  --ensure-on-bed \
  --clone-objects "1,1" \
  --slice 0 \
  --export-3mf "$JOB_DIR/arranged-project.3mf" \
  /abs/path/01_case.stl /abs/path/02_lid.stl
```

Keep `--orient 0` when your CAD script already placed the intended flat face at `Z=0`; pass `--orient 1` only when you want Auto Orient.

### Step B.5 (CRITICAL — between Pass 1 and Pass 2): Repair `arranged-project.3mf` XML
Current Bambu Studio CLI builds can emit unescaped double quotes in `Metadata/model_settings.config` inside `arranged-project.3mf` (for example `key="compatible_printers" value=""Bambu Lab A1 mini 0.4 nozzle""`). Escape those inner quotes to `&quot;` and verify XML parses cleanly **before** running Pass 2.

### Step C: Pass 2 — Export each printable plate with `--min-save`
Read `Metadata/slice_info.config` from `arranged-project.3mf` to count plates, then export each plate index `1..N` as a print-only `.gcode.3mf`:

```bash
BambuStudio \
  --datadir "$JOB_DIR/slicer-data" \
  --debug 3 \
  --orient 0 \
  --arrange 0 \
  --slice "$PLATE_INDEX" \
  --min-save \
  --export-3mf "$JOB_DIR/${LABEL}-plate-${PLATE_INDEX}.gcode.3mf" \
  "$JOB_DIR/arranged-project.3mf"
```

### Step D: Validate the `.gcode.3mf`, repair post-slice quirks, and extract previews
A `.gcode.3mf` is a ZIP archive. Validate before showing it to the user:
1. **Print-only check:** `3D/3dmodel.model` must contain **no** `<object>` or `<item>` nodes (confirms `--min-save` produced a send-ready file that opens directly to Preview -> Print plate without re-slicing).
2. **G-code integrity & height/layers:** Verify `Metadata/plate_<n>.gcode` matches `Metadata/plate_<n>.gcode.md5`. Parse layer count and max height directly from G-code header comments:
   - `^; total layer number: (\d+)`
   - `^; max_z_height: ([0-9.]+)`
3. **Bounds & settings:** Verify `outside == "false"` and every object has `skipped == "false"` in `Metadata/slice_info.config`, `bbox_all` in `Metadata/plate_<n>.json` stays within `[0, build_volume_mm]`, and `Metadata/project_settings.config` matches the requested machine/filament/bed.
4. **Warnings:** Ignore the expected `not_support_traditional_timelapse` notice; fail/review on any other slicer warning.
5. **Known post-slice XML quirks:**
   - Empty `printer_model_id` in `Metadata/slice_info.config`: look up `model_id` from the **separate `machine_model` file** `profiles/BBL/machine/<printer_model>.json` (e.g. `Bambu Lab A1 mini.json`), **not** the nozzle-specific profile (`Bambu Lab A1 mini 0.4 nozzle.json`).
   - Invalid/NaN `first_layer_time`: remove that optional metadata tag rather than inventing a time.
6. **Extract real bed previews:** Pull `Metadata/plate_<n>.png` (isometric preview) and `Metadata/top_<n>.png` (top-down layout) directly from the `.gcode.3mf` ZIP.

---

## 3. Show the real slice before printing

For every new or revised print, show the user:
- The extracted `plate-<n>-preview.png` (and `plate-<n>-top.png` for multi-part beds).
- Part names, orientation, supports on/off, estimated time, filament grams, layer count, and max height.
- Path to the ready-to-print `.gcode.3mf`.

A CAD render or text summary never replaces inspecting the real sliced bed preview.

---

## 4. Shared JSON print ledger rules

`slice_bambu.py` writes an atomic `ledger.json` beside the job folders:
- Use a stable `--request-key` per revision (e.g. `case-v2`); if the source STL SHA-256 changes, bump the revision key (`case-v3`) so agents never mix up stale STLs.
- Record terminal states (`printed`, `failed`, `cancelled`, `skipped`, `replaced`) only from actual user confirmation or camera observation — never infer completion or a clear build plate from elapsed time.
- Ask the user to check first-layer adhesion on real prints; layer count alone never proves extrusion.

---

## 5. Open-source alternatives

If you want a dedicated MCP server or direct MQTT/FTPS printer control instead of a single stdlib slicing script:
- **`ZHT0711/bambu-slice-mcp`** or **`jeff-roche/orca-mcp`** — dedicated MCP servers for headless Bambu Studio / OrcaSlicer CLI slicing.
- **`griches/bambu-mcp`** (`npx @griches/bambu-mcp`) or **`DMontgomery40/bambu-printer-mcp`** — direct local printer control, AMS/telemetry, and uploads over MQTT/FTPS (requires Bambu LAN-only / Developer Mode).
