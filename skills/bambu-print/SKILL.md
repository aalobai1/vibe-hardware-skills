---
name: bambu-print
description: Slice STL models headlessly through the Bambu Studio CLI, extract real bed preview images plus time and filament estimates, validate generated .gcode.3mf archives, and track revisions in a shared JSON print ledger. Use when preparing, slicing, previewing, or tracking 3D prints on a Bambu Lab printer without hacky GUI automation.
---

# Bambu Print (CLI Slicer + Print Ledger)

Automating the Bambu Studio desktop GUI directly is brittle. Instead, wrap the installed Bambu Studio CLI to slice STLs headlessly in an isolated data directory, validate the output `.gcode.3mf`, render the real bed preview for inspection, and record every job in a local JSON print ledger.

---

## 1. Prerequisites & printer configuration

Confirm once with the user (and store in a local project config):
- Installed Bambu Studio binary (on macOS: `/Applications/BambuStudio.app/Contents/MacOS/BambuStudio`; bundled profiles under `/Applications/BambuStudio.app/Contents/Resources/profiles/BBL/`).
- Printer model & nozzle (e.g., `Bambu Lab A1 mini 0.4 nozzle` — 180 x 180 x 180 mm build volume).
- Default process (e.g., `0.20mm Standard @BBL A1M`), filament profile (e.g., `Bambu PLA Basic @BBL A1M`), and bed type (`Textured PEI Plate`).

Never invent filament or build-volume settings. Confirm the loaded spool and clear plate before printing.

---

## 2. Headless CLI slicing workflow

### Step A: Resolve Bambu Studio's JSON profile inheritance
Bambu Studio's bundled JSON profiles use `inherits` and `include` chains. Before passing settings to `--load-settings` and `--load-filaments`, flatten each profile recursively from `profiles/BBL/{machine,process,filament}/<name>.json`:

```python
def resolve_profile(profiles_dir, kind, name, seen=()):
    if name in seen or "/" in name or "\\" in name:
        raise ValueError(f"Invalid profile inheritance: {name}")
    data = json.loads((profiles_dir / kind / f"{name}.json").read_text())
    out = {}
    if data.get("inherits"):
        out.update(resolve_profile(profiles_dir, kind, data["inherits"], seen + (name,)))
    for inc in data.get("include", []):
        out.update(resolve_profile(profiles_dir, kind, inc, seen + (name,)))
    out.update(data)
    out.pop("inherits", None)
    out.pop("include", None)
    return out
```

Write the flattened `machine.json`, `process.json` (setting `enable_support` to `"1"` or `"0"`), and `filament.json` into a per-job directory.

### Step B: Two-pass headless CLI slice (isolated `--datadir`)
Always pass a per-job `--datadir` so headless slicing never corrupts the user's open Bambu Studio session.

**Pass 1 — Arrange and slice all input STLs into an intermediate project:**
```bash
/Applications/BambuStudio.app/Contents/MacOS/BambuStudio \
  --datadir "$JOB_DIR/slicer-data" \
  --debug 3 \
  --load-settings "$JOB_DIR/machine.json;$JOB_DIR/process.json" \
  --load-filaments "$JOB_DIR/filament.json" \
  --orient 0 \
  --arrange 1 \
  --allow-rotations \
  --avoid-extrusion-cali-region \
  --ensure-on-bed \
  --clone-objects "1" \
  --slice 0 \
  --export-3mf "$JOB_DIR/arranged-project.3mf" \
  /abs/path/to/part.stl
```
- Use `--orient 1` only when you want Auto Orient; keep `--orient 0` when your CAD script already placed the intended flat face on `Z=0`.
- Pass multiple STL files as separate arguments instead of merging them into one mesh.

**Pass 2 — Export each printable plate with `--min-save`:**
Inspect `Metadata/slice_info.config` inside `arranged-project.3mf` to count plates, then export each plate index `1..N` as a print-only `.gcode.3mf`:
```bash
/Applications/BambuStudio.app/Contents/MacOS/BambuStudio \
  --datadir "$JOB_DIR/slicer-data" \
  --debug 3 \
  --orient 0 \
  --arrange 0 \
  --slice "$PLATE_INDEX" \
  --min-save \
  --export-3mf "$JOB_DIR/${LABEL}-plate-${PLATE_INDEX}.gcode.3mf" \
  "$JOB_DIR/arranged-project.3mf"
```
`--min-save` produces a print-only archive so opening it in Bambu Studio goes straight to **Preview -> Print plate** without forcing a re-slice.

### Step C: Validate the `.gcode.3mf` and handle known CLI quirks
A `.gcode.3mf` is a ZIP archive. Validate it before showing it to the user:
1. Confirm `Metadata/plate_<n>.gcode` exists and matches `Metadata/plate_<n>.gcode.md5`.
2. Parse `Metadata/slice_info.config` and verify:
   - `outside == "false"` (nothing exceeds the build volume).
   - Every requested object is present (`skipped == "false"`).
   - Read estimated time (`prediction` seconds) and filament weight (`weight` grams).
3. Parse `Metadata/plate_<n>.json` and check `bbox_all` fits inside `[0, build_volume_mm]`.
4. **Known Bambu CLI XML quirks to handle safely:**
   - `Metadata/model_settings.config` in the arranged project can emit unescaped double quotes around `compatible_printers` / `print_extruder_variant` (e.g., `value=""Bambu Lab A1 mini 0.4 nozzle""`). Escape inner quotes to `&quot;` and re-parse with `xml.etree.ElementTree` before Pass 2.
   - `Metadata/slice_info.config` can emit an empty `printer_model_id` (fill from the machine profile's `model_id`) or an uninitialized/NaN `first_layer_time` (drop that optional tag if invalid).
5. Extract the real slicer preview PNGs straight from the ZIP:
   - `Metadata/plate_<n>.png` (isometric bed preview)
   - `Metadata/top_<n>.png` (top-down bed layout)

---

## 3. Show the real slice before printing

For every new or revised part, always show the user:
- The extracted `plate_<n>.png` (and `top_<n>.png` for multi-part beds).
- Part name(s), orientation, supports on/off, estimated print time, filament grams, and layer count.
- Path to the ready-to-print `.gcode.3mf`.

A CAD render or text summary does **not** replace showing the actual sliced bed preview.

---

## 4. Maintain a shared JSON print ledger

Fast hardware iteration generates lots of revisions (`case-v1.stl`, `case-v2.stl`, `clamp-reprint.stl`). Keep a single lock-protected `print-ledger.json` so agents never slice or reference stale STLs:

```json
{
  "jobs": {
    "a1b2c3d4": {
      "request_key": "enclosure-case-v2",
      "label": "case-v2",
      "state": "ready",
      "source": "/path/to/01_case_v2.stl",
      "sha256": "...",
      "artifact": "/path/to/case-v2-plate-1.gcode.3mf",
      "preview": "/path/to/plate-1-preview.png",
      "estimated_seconds": 3420,
      "filament_g": 28.4,
      "supports": false,
      "created_at": "2026-12-23T19:00:00Z"
    }
  }
}
```

Ledger rules:
- Use a stable `request_key` per logical part revision; reject reuse if the source STL SHA-256 changed (force a new revision key like `-r2`).
- Track terminal states (`printed`, `failed`, `cancelled`, `skipped`, `replaced`) based only on real user confirmation or camera observation — never infer completion or a clear plate from elapsed time.
- Ask the user to verify first-layer adhesion on real prints; layer count alone never proves extrusion.
