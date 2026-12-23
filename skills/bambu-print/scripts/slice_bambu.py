#!/usr/bin/env python3
"""Headless Bambu Studio CLI slicer + validated .gcode.3mf + JSON print ledger.

Zero external dependencies (Python 3.9+ stdlib only).
Works on macOS out of the box; pass --bambu-bin and --profiles-dir on Linux/Windows.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile

try:
    import fcntl
except ImportError:
    fcntl = None  # Windows fallback


DEFAULT_APP = Path("/Applications/BambuStudio.app")
DEFAULT_BIN = DEFAULT_APP / "Contents/MacOS/BambuStudio"
DEFAULT_PROFILES = DEFAULT_APP / "Contents/Resources/profiles/BBL"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path: Path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    os.replace(tmp, path)


@contextmanager
def open_ledger(ledger_path: Path):
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger_path.with_suffix(".lock")
    with lock_path.open("a") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        data = json.loads(ledger_path.read_text()) if ledger_path.exists() else {"jobs": {}}
        yield data
        write_json_atomic(ledger_path, data)


def resolve_profile(profiles_dir: Path, kind: str, name: str, seen=()):
    """Flatten Bambu Studio's inherits/include profile chain into one JSON dict."""
    if name in seen or "/" in name or "\\" in name:
        raise ValueError(f"Invalid profile inheritance: {name}")
    src = profiles_dir / kind / f"{name}.json"
    if not src.is_file():
        raise FileNotFoundError(f"Profile not found: {src}")
    data = json.loads(src.read_text())
    out = {}
    if data.get("inherits"):
        out.update(resolve_profile(profiles_dir, kind, data["inherits"], seen + (name,)))
    for inc in data.get("include", []):
        out.update(resolve_profile(profiles_dir, kind, inc, seen + (name,)))
    out.update(data)
    out.pop("inherits", None)
    out.pop("include", None)
    return out


def repair_arranged_metadata(path: Path, machine: str):
    """Escape known unquoted compatibility attributes emitted by Bambu Studio CLI."""
    with zipfile.ZipFile(path) as z:
        raw = z.read("Metadata/model_settings.config")
        repaired = raw
        for key, value in [
            ("compatible_printers", machine),
            ("print_extruder_variant", "Direct Drive Standard"),
        ]:
            broken = f'key="{key}" value=""{value}""'.encode()
            fixed = f'key="{key}" value="&quot;{value}&quot;"'.encode()
            repaired = repaired.replace(broken, fixed)
        ET.fromstring(repaired)
        if repaired == raw:
            return
        tmp = path.with_suffix(".repair")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            for item in z.infolist():
                out.writestr(
                    item,
                    repaired if item.filename == "Metadata/model_settings.config" else z.read(item),
                )
    os.replace(tmp, path)


def lookup_model_id(profiles_dir: Path, printer_model: str) -> str:
    """Read printer model_id from the separate machine_model JSON file."""
    model_file = profiles_dir / "machine" / f"{printer_model}.json"
    if not model_file.is_file():
        return ""
    return json.loads(model_file.read_text()).get("model_id", "")


def validate_and_repair_plate(
    path: Path,
    profiles_dir: Path,
    machine: str,
    filament: str,
    bed: str,
    build_volume: float,
    expected_objects: int,
    repair: bool = True,
):
    """Validate print-only .gcode.3mf archive and repair known CLI metadata quirks."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive entries.")
        model_xml = ET.fromstring(z.read("3D/3dmodel.model"))
        if model_xml.findall(".//{*}object") or model_xml.findall(".//{*}item"):
            raise ValueError("Editable project archive detected. Expected print-only --min-save output.")
        gnames = [n for n in names if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)]
        if len(gnames) != 1:
            raise ValueError(f"Expected 1 printable plate, found {len(gnames)}.")
        plate_number = int(re.search(r"plate_(\d+)", gnames[0]).group(1))
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        printer_model = cfg.get("printer_model", "")
        if cfg.get("printer_settings_id") != machine:
            raise ValueError(f"Wrong machine profile: {cfg.get('printer_settings_id')}")
        if cfg.get("filament_settings_id") != [filament]:
            raise ValueError(f"Wrong filament profile: {cfg.get('filament_settings_id')}")
        if cfg.get("curr_bed_type") != bed:
            raise ValueError(f"Wrong bed type: {cfg.get('curr_bed_type')}")

        xml = ET.fromstring(z.read("Metadata/slice_info.config"))
        plates = xml.findall("plate")
        if len(plates) != 1:
            raise ValueError(f"Expected 1 plate in slice_info.config, found {len(plates)}.")
        plate = plates[0]
        objects = [o.attrib for o in plate.findall("object")]
        if any(o.get("skipped") != "false" for o in objects):
            raise ValueError("One or more objects were skipped during slicing.")
        if len(objects) != expected_objects:
            raise ValueError(f"Expected {expected_objects} objects, got {len(objects)}.")
        meta = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
        if meta.get("outside") != "false":
            raise ValueError("One or more objects exceed the build area.")

        plate_geom = json.loads(z.read(f"Metadata/plate_{plate_number}.json"))
        bbox = plate_geom["bbox_all"]
        if len(bbox) != 4 or not all(math.isfinite(x) for x in bbox) or min(bbox) < 0 or max(bbox) > build_volume:
            raise ValueError(f"First-layer bounds {bbox} exceed build volume {build_volume} mm.")

        gc_bytes = z.read(gnames[0])
        gc_md5 = z.read(gnames[0] + ".md5").decode().strip().lower()
        if gc_md5 != hashlib.md5(gc_bytes).hexdigest():
            raise ValueError("G-code MD5 checksum mismatch.")
        gc_text = gc_bytes.decode("utf-8", errors="replace")
        heights = re.findall(r"^; max_z_height: ([0-9.]+)", gc_text, re.M)
        layers = re.findall(r"^; total layer number: (\d+)", gc_text, re.M)
        if not heights or not 0 < float(heights[0]) <= build_volume or not layers or int(layers[0]) < 1:
            raise ValueError("Invalid sliced height or layer count in G-code header.")

        model_id = lookup_model_id(profiles_dir, printer_model)
        changed = False
        if model_id and not meta.get("printer_model_id") and repair:
            for m in plate.findall("metadata"):
                if m.get("key") == "printer_model_id":
                    m.set("value", model_id)
                    changed = True

        for m in list(plate.findall("metadata")):
            if m.get("key") == "first_layer_time":
                try:
                    val = float(m.get("value", "nan"))
                except ValueError:
                    val = float("nan")
                if not math.isfinite(val) or not 0 <= val <= float(meta["prediction"]):
                    if repair:
                        plate.remove(m)
                        changed = True
                    else:
                        raise ValueError("Invalid first_layer_time metadata.")

        warnings = [w.attrib for w in plate.findall("warning")]
        blocking = [w for w in warnings if w.get("msg") != "not_support_traditional_timelapse"]
        if blocking:
            raise ValueError("Slicer warnings require review: " + json.dumps(blocking))

        if changed:
            tmp = path.with_suffix(".repair")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
                for n in names:
                    payload = (
                        ET.tostring(xml, encoding="utf-8", xml_declaration=True)
                        if n == "Metadata/slice_info.config"
                        else z.read(n)
                    )
                    out.writestr(n, payload)
    if changed:
        os.replace(tmp, path)

    return {
        "printer_model": printer_model,
        "printer_model_id": model_id,
        "plate_number": plate_number,
        "layers": int(layers[0]),
        "height_mm": float(heights[0]),
        "estimated_seconds": int(meta["prediction"]),
        "filament_g": float(meta["weight"]),
        "first_layer_bounds_mm": bbox,
        "support_used": meta.get("support_used") == "true",
        "objects": objects,
        "warnings": warnings,
        "metadata_repaired": changed,
    }


def main():
    p = argparse.ArgumentParser(description="Headless Bambu Studio CLI slicer + JSON ledger.")
    p.add_argument("--stl", nargs="+", required=True, help="One or more STL files in mm.")
    p.add_argument("--label", default="part", help="Short output label.")
    p.add_argument("--request-key", required=True, help="Stable key per revision (e.g. case-v2).")
    p.add_argument("--out-dir", default="./print-jobs", help="Directory for job folders & ledger.json.")
    p.add_argument("--machine", default="Bambu Lab A1 mini 0.4 nozzle")
    p.add_argument("--process", default="0.20mm Standard @BBL A1M")
    p.add_argument("--filament", default="Bambu PLA Basic @BBL A1M")
    p.add_argument("--bed", default="Textured PEI Plate")
    p.add_argument("--build-volume", type=float, default=180.0, help="Max X/Y/Z build volume in mm.")
    p.add_argument("--supports", action="store_true", help="Enable supports.")
    p.add_argument("--auto-orient", action="store_true", help="Let Bambu Studio auto-orient parts.")
    p.add_argument("--copies", type=int, default=1, help="Copies of each input STL.")
    p.add_argument("--bambu-bin", default=str(DEFAULT_BIN), help="Path to BambuStudio binary.")
    p.add_argument("--profiles-dir", default=str(DEFAULT_PROFILES), help="Path to BBL profiles dir.")
    args = p.parse_args()

    bambu_bin = Path(args.bambu_bin)
    profiles_dir = Path(args.profiles_dir)
    if not bambu_bin.is_file():
        sys.exit(f"Bambu Studio binary not found: {bambu_bin}")

    stls = [Path(s).expanduser().resolve(strict=True) for s in args.stl]
    if any(s.suffix.lower() != ".stl" for s in stls):
        sys.exit("All inputs must be .stl files in millimetres.")
    if len(stls) != len(set(stls)):
        sys.exit("Duplicate STL paths; use --copies instead.")

    out_root = Path(args.out_dir).expanduser().resolve()
    ledger_path = out_root / "ledger.json"
    part_hashes = [{"source": str(s), "sha256": sha256_file(s)} for s in stls]
    fingerprint = {
        "parts": part_hashes,
        "supports": args.supports,
        "copies": args.copies,
        "auto_orient": args.auto_orient,
        "machine": args.machine,
        "process": args.process,
        "filament": args.filament,
        "bed": args.bed,
    }

    with open_ledger(ledger_path) as data:
        for existing in data["jobs"].values():
            if existing["request_key"] == args.request_key:
                if existing.get("fingerprint") != fingerprint:
                    sys.exit("request_key already exists with different inputs; use a new revision key.")
                print(json.dumps(existing, indent=2))
                return

    jid = uuid.uuid4().hex[:12]
    job_dir = out_root / jid
    job_dir.mkdir(parents=True, exist_ok=True)

    snapshots = []
    for i, src in enumerate(stls, 1):
        dst = job_dir / f"{i:02d}-{re.sub(r'[^A-Za-z0-9_.-]', '_', src.name)}"
        shutil.copyfile(src, dst)
        snapshots.append(dst)

    for kind, name in [("machine", args.machine), ("process", args.process), ("filament", args.filament)]:
        cfg = resolve_profile(profiles_dir, kind, name)
        if kind == "machine":
            cfg["curr_bed_type"] = args.bed
        if kind == "process":
            cfg["enable_support"] = "1" if args.supports else "0"
        write_json_atomic(job_dir / f"{kind}.json", cfg)

    arranged = job_dir / "arranged-project.3mf"
    clone_spec = ",".join([str(args.copies)] * len(snapshots))
    pass1_cmd = [
        str(bambu_bin),
        "--datadir", str(job_dir / "slicer-data"),
        "--debug", "3",
        "--load-settings", f"{job_dir / 'machine.json'};{job_dir / 'process.json'}",
        "--load-filaments", str(job_dir / "filament.json"),
        "--orient", "1" if args.auto_orient else "0",
        "--arrange", "1",
        "--allow-rotations",
        "--avoid-extrusion-cali-region",
        "--ensure-on-bed",
        "--clone-objects", clone_spec,
        "--slice", "0",
        "--export-3mf", str(arranged),
        *[str(s) for s in snapshots],
    ]
    with (job_dir / "pass1-slicer.log").open("w") as log:
        r = subprocess.run(pass1_cmd, stdout=log, stderr=log, timeout=600)
    if r.returncode != 0 or not arranged.is_file():
        sys.exit(f"Pass 1 failed ({r.returncode}). Check {job_dir / 'pass1-slicer.log'}")

    # Step B.5: Repair known unescaped XML quotes before Pass 2.
    repair_arranged_metadata(arranged, args.machine)

    with zipfile.ZipFile(arranged) as z:
        plate_nodes = ET.fromstring(z.read("Metadata/slice_info.config")).findall("plate")
    expected_total = len(snapshots) * args.copies
    if not plate_nodes or sum(len(pn.findall("object")) for pn in plate_nodes) != expected_total:
        sys.exit("Arranged batch is missing one or more requested objects.")

    plates_out = []
    for idx, plate_node in enumerate(plate_nodes, 1):
        count = len(plate_node.findall("object"))
        out_3mf = job_dir / f"{args.label}-{jid}-plate-{idx}.gcode.3mf"
        pass2_cmd = [
            str(bambu_bin),
            "--datadir", str(job_dir / "slicer-data"),
            "--debug", "3",
            "--orient", "0",
            "--arrange", "0",
            "--slice", str(idx),
            "--min-save",
            "--export-3mf", str(out_3mf),
            str(arranged),
        ]
        with (job_dir / f"plate-{idx}-slicer.log").open("w") as log:
            r = subprocess.run(pass2_cmd, stdout=log, stderr=log, timeout=600)
        if r.returncode != 0 or not out_3mf.is_file():
            sys.exit(f"Pass 2 failed on plate {idx} ({r.returncode}).")

        summary = validate_and_repair_plate(
            out_3mf, profiles_dir, args.machine, args.filament, args.bed, args.build_volume, count, repair=True
        )
        validate_and_repair_plate(
            out_3mf, profiles_dir, args.machine, args.filament, args.bed, args.build_volume, count, repair=False
        )
        with zipfile.ZipFile(out_3mf) as z:
            n = summary["plate_number"]
            preview_png = job_dir / f"plate-{idx}-preview.png"
            top_png = job_dir / f"plate-{idx}-top.png"
            preview_png.write_bytes(z.read(f"Metadata/plate_{n}.png"))
            top_png.write_bytes(z.read(f"Metadata/top_{n}.png"))

        plates_out.append({
            "plate_index": idx,
            "artifact": str(out_3mf),
            "artifact_sha256": sha256_file(out_3mf),
            "preview": str(preview_png),
            "top_view": str(top_png),
            "summary": summary,
        })

    record = {
        "job_id": jid,
        "label": args.label,
        "request_key": args.request_key,
        "state": "ready",
        "created_at": utc_now(),
        "fingerprint": fingerprint,
        "plates": plates_out,
    }
    with open_ledger(ledger_path) as data:
        data["jobs"][jid] = record
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
