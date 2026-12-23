---
name: hardware-studio
description: Plan, source, model in Python CAD, and visually verify a physical hardware prototype before buying parts or 3D printing. Forces a structured BOM (bill of materials) with exact mm dimensions, Python CAD (CadQuery/trimesh) with automated geometry assertions, and a local interactive HTML/Three.js exploded viewer. Use when starting or iterating on a hardware project.
---

# Hardware Studio

A repeatable workflow for software engineers building physical hardware with coding agents. The main rule: **force the agent to visualize every part, dimension, and assembly before spending money or filament.**

---

## 1. Define the build

Create a clean folder for the device (or revision, e.g. `my-sensor-v1/`) with a short `START-HERE.txt`:
- What the device does (1-2 sentences).
- Key constraints (size target, power source, mount style, environment).
- Open physical questions that require real testing.

Treat a major redesign as a new version folder (`v2/`) instead of overwriting working files.

---

## 2. Source real parts & keep one structured BOM

A **BOM (bill of materials)** is the master shopping and engineering list of every component the project needs. Keep it in `bom.json` inside the project folder so CAD scripts and assembly guides share one source of truth:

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

Sourcing rules:
- **Start with ESP32 ecosystems when they fit.** Boards like the XIAO ESP32-S3 Sense, Adafruit ESP32-S3 Feather, or standard ESP32 starter kits are cheap, have Wi-Fi + Bluetooth built in, and have huge library support (Arduino / ESP-IDF / CircuitPython). If the user wants to avoid soldering on v1, plug-and-play ecosystems like STEMMA QT / Qwiic cables work well, though soldering is fine too.
- **Real dimensions and prices only.** Never invent a SKU, board dimension, or price. Leave `unit_usd` null and explain in `note` if a price is unverified; separate `kind: "buy"` from `kind: "estimate"`.
- **Cart automation safety:** If the user asks you to add BOM items to a supplier cart (Amazon, DigiKey, Adafruit) via browser automation, **always stop before payment**. Show the itemized cart and total and wait for explicit confirmation. Never place an order or submit payment autonomously.

---

## 3. Model in Python CAD with automated assertions

Write one self-contained `build_cad.py` per revision using **CadQuery** (or **trimesh** for lightweight procedural meshes) in **millimetres**:

```bash
uv run --quiet --with cadquery==2.8.0 --with trimesh python build_cad.py
```

Structure `build_cad.py` like testable software:
- **All dimensions and tolerances at the top of the file.**
  - Typical FDM 3D-printing starting clearances (treat as starting points, not guarantees):
    - M3 through-hole: `3.4 mm`
    - M3 self-tap pilot: `2.6 mm`
    - Captive hex nut pocket: `+0.4 mm` per face
    - Printed threads / sliding fits: `0.30 - 0.35 mm` radial clearance
- **Model real electronics as bounding envelopes** (`*_ENVELOPE` solids from `bom.json` dimensions or vendor STEP files) so screws, bosses, and ribs cannot intersect a PCB or battery.
- **Run literal geometry assertions before exporting STLs:**
  - `assert s.val().isValid()` and `assert len(s.solids().vals()) == 1` (valid single manifold solid per part).
  - `assert sum(v.Volume() for v in part_a.intersect(part_b).solids().vals()) < 0.001` (zero unwanted overlap between mating parts or electronics envelopes).
  - `assert abs(part_zmin) < 0.001` (print-ready parts sit flat on `Z=0`).
- **Export everything together:**
  - Per-part `.step` and `.stl` (`tolerance=0.08, angularTolerance=0.15`), oriented flat on the print bed.
  - Full `assembly.step`.
  - `mesh-data.json` (tessellated vertices/faces + part metadata) for the local 3D viewer.
  - `validation.json` recording checked dimensions, overlap volume, and explicit physical limitations (fit, strength, and thermal behavior still require a real print test).

---

## 4. Build an interactive local 3D exploded viewer

Before printing or ordering anything, generate a self-contained local `viewer.html` (HTML + Three.js / WebGL reading `mesh-data.json`) so the user can visually inspect the whole build in the browser:

- **Controls:** `Assembled` / `Exploded` toggle, continuous **Part separation** slider (`0%` to `100%`), `Clear case` (translucent shell to inspect internals), and standard camera angles (`Front`, `Back`, `Top`, `Reset`).
- **Numbered callouts linked to the BOM:** Clicking a part highlights it in 3D and shows its exact dimensions, SKU, price, and fit notes.
- **Parts & cost summary:** Full BOM table right below the 3D canvas with known total cost plus any unpriced/estimated items clearly flagged.
- **What is not proven:** Explicit checklist of physical risks (tolerances, cable bend radius, battery clearance, mount strength).

Open and verify the rendered `viewer.html` before moving to printing.

---

## 5. Hand off to printing and desk assembly

- **Printing:** Hand the exported `.stl` files to the [`bambu-print`](../bambu-print/SKILL.md) workflow (or your preferred CLI slicer) so you inspect the real bed preview before printing. Print a quick fit coupon first for tight screw holes or snap-fits.
- **Assembly:** Once parts arrive and enclosures come off the printer, switch to [`desk-bench`](../desk-bench/SKILL.md) so the agent can see your actual workbench, match parts against `bom.json`, and point directly to connectors on the live desk photo.
