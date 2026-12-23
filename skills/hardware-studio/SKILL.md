---
name: hardware-studio
description: Plan, source parts, model enclosures and 3D-printed cases in Python CAD, and visually verify a physical hardware prototype before buying parts or printing. Forces a structured BOM (bill of materials) with exact mm dimensions, Python CAD (CadQuery/trimesh) with automated geometry assertions, and a standalone interactive WebGL exploded viewer. Use when starting or iterating on a hardware project.
license: MIT
compatibility: macOS, Linux, Windows. Uses uv with Python 3.12 for CadQuery 2.8.0 and a zero-CDN standalone WebGL HTML viewer.
---

# Hardware Studio

A repeatable workflow for software engineers building physical hardware with coding agents. The core rule: **force the agent to visualize every part, dimension, and assembly before spending money or filament.**

This skill ships a standalone WebGL exploded viewer template (`assets/viewer-template.html`) and bundler (`scripts/build_viewer.py`).

---

## 1. Define the build

Create a clean folder for the device (or revision, e.g. `my-sensor-v1/`) with a short `START-HERE.txt`:
- What the device does (1-2 sentences).
- Key constraints (size target, power source, mount style, environment).
- Open physical questions that require real testing.

Treat a major redesign as a new version folder (`v2/`) instead of overwriting working files.

---

## 2. Source real parts & maintain one structured BOM

A **BOM (bill of materials)** is the master shopping and engineering list of every component the project needs. Keep it in `bom.json` inside the project folder using this schema (shared with the `desk-bench` skill):

```json
[
  {
    "id": "p01",
    "name": "Seeed XIAO ESP32-S3 Sense",
    "qty": 1,
    "unit_usd": 13.99,
    "kind": "buy",
    "vendor": "Seeed / DigiKey / Amazon",
    "sku": "113991115",
    "url": "https://...",
    "dims_mm": [21.0, 17.5, 11.0],
    "status": "needed",
    "note": "Wi-Fi + BLE + camera + mic on one board"
  }
]
```

Valid `status` values: `needed`, `ordered`, `received`, `printed`, `installed`.

Sourcing rules:
- **Start with ESP32 kits when they fit.** Boards like the XIAO ESP32-S3 Sense, Adafruit ESP32-S3 Feather, or inexpensive ESP32 starter kits have Wi-Fi + Bluetooth built in and huge firmware support (Arduino / ESP-IDF / CircuitPython). If the user wants to avoid soldering on v1, snap-together ecosystems like STEMMA QT / Qwiic cables work well, though soldering is fine too.
- **Real dimensions and prices only.** Never invent a SKU, board dimension, or price. Leave `unit_usd` null and explain in `note` if unverified; separate `kind: "buy"` from `kind: "estimate"`.
- **Cart automation safety:** If the user asks you to add BOM items to a supplier cart (Amazon, DigiKey, Adafruit) via browser automation, **always stop before payment**. Show the itemized cart and total and wait for explicit confirmation. Never place an order or submit payment autonomously.

---

## 3. Model in Python CAD with automated assertions

Write one self-contained `build_cad.py` per revision using **CadQuery** (or **trimesh** for lightweight procedural meshes) in **millimetres**.

**Python version note:** `cadquery==2.8.0` (via `cadquery-ocp` / `vtk`) requires Python `3.11–3.12` and fails to resolve on Python `3.13+`. Always pin `--no-project --python 3.12` with `uv`:

```bash
uv run --quiet --no-project --python 3.12 --with cadquery==2.8.0 --with trimesh python build_cad.py
```

Structure `build_cad.py` like testable software:
- **Keep all dimensions and print clearances as variables at the top.**
  - Typical FDM starting clearances (treat as starting points, not measured guarantees):
    - M3 through-hole: `3.4 mm`
    - M3 self-tap pilot: `2.6 mm`
    - Captive hex nut pocket: `+0.4 mm` per face
    - Printed threads / sliding fits: `0.30 – 0.35 mm` radial clearance
- **Model real electronics as bounding envelopes** (`*_ENVELOPE` solids from `bom.json` dimensions or vendor STEP files) so screws, bosses, and ribs cannot intersect a PCB or battery.
- **Run literal geometry assertions before exporting STLs:**
  - `assert s.val().isValid()` and `assert len(s.solids().vals()) == 1` (valid single manifold solid per part).
  - `assert sum(v.Volume() for v in part_a.intersect(part_b).solids().vals()) < 0.001` (zero unwanted overlap between mating parts or electronics envelopes).
  - `assert abs(s.val().BoundingBox().zmin) < 0.001` (print-ready parts sit flat on `Z=0` — use `BoundingBox().zmin`, which is safe even for curved/filleted bottoms).
- **Export artifacts together:**
  - Per-part `.step` and `.stl` (`tolerance=0.08, angularTolerance=0.15`), oriented flat on the print bed.
  - Full `assembly.step`.
  - `mesh-data.json` for the viewer, using `verts, faces = s.val().tessellate(0.15, 0.2)`:
    ```json
    [
      {
        "name": "01_case",
        "kind": "enclosure",
        "color": [0.76, 0.78, 0.82],
        "explode": [0, 0, 0],
        "vertices": [[0.0, 0.0, 0.0]],
        "faces": [[0, 1, 2]]
      }
    ]
    ```
    (`kind` is `"enclosure"`, `"component"`, or `"hardware"`; `"enclosure"` parts turn translucent when **Clear case** is toggled.)
  - `validation.json` recording checked dimensions, overlap volumes, and explicit physical limitations (fit, strength, and thermal behavior still require a real print test).

---

## 4. Build a standalone interactive 3D exploded viewer

**CORS / `file://` trap:** Do not write an HTML page that `fetch()`es `mesh-data.json` and tell the user to double-click it — browsers block `fetch()` over `file://`, and CDN Three.js ES modules break offline.

Instead, bundle `mesh-data.json` and `bom.json` directly into a single zero-CDN HTML file using the included script (or serve over `python3 -m http.server` if you build a custom multi-file viewer):

```bash
python3 scripts/build_viewer.py \
  --mesh ./mesh-data.json \
  --bom ./bom.json \
  --title "My Sensor V1" \
  --out ./viewer.html
```

The generated `viewer.html` opens directly over `file://` with:
- Drag-to-rotate and scroll-to-zoom pure WebGL rendering (auto-centered and auto-scaled to any model).
- **Assembled / Exploded / Clear case / Front / Top / Side / Reset** buttons plus a continuous **Part separation** slider.
- Click-to-isolate part list and a live **BOM & cost summary table** below the canvas.

Always open and visually inspect `viewer.html` before buying parts or slicing STLs.

---

## 5. Hand off to printing and desk assembly

- **Printing:** Use the `bambu-print` skill (or your preferred CLI slicer) to slice the exported `.stl` files headlessly and inspect the real bed preview before printing. Print a small fit coupon first for tight screw holes or snap-fits.
- **Desk assembly:** Once parts arrive and enclosures come off the printer, switch to the `desk-bench` skill so your agent can see your actual workbench, reconcile parts against `bom.json`, and draw arrows directly onto the live desk photo.
