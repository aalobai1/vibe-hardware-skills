#!/usr/bin/env python3
"""Bundle mesh-data.json and optional bom.json into a single self-contained viewer.html.

Opens directly via file:// with zero CDN or CORS issues.
"""
import argparse
import html
import json
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description="Build standalone interactive WebGL exploded viewer.")
    p.add_argument("--mesh", required=True, help="Path to mesh-data.json.")
    p.add_argument("--bom", help="Optional path to bom.json.")
    p.add_argument("--out", default="viewer.html", help="Output HTML path.")
    p.add_argument("--title", default="Hardware Assembly Viewer")
    p.add_argument("--subtitle", default="CAD geometry in mm · verify fit on a real print")
    args = p.parse_args()

    template_path = Path(__file__).resolve().parent.parent / "assets/viewer-template.html"
    tpl = template_path.read_text()

    mesh_data = json.loads(Path(args.mesh).read_text())
    bom_data = json.loads(Path(args.bom).read_text()) if args.bom and Path(args.bom).is_file() else []

    out_html = (
        tpl.replace("__TITLE__", html.escape(args.title))
        .replace("__SUBTITLE__", html.escape(args.subtitle))
        .replace("__MESH_DATA__", json.dumps(mesh_data))
        .replace("__BOM_DATA__", json.dumps(bom_data))
    )
    out_path = Path(args.out).expanduser().resolve()
    out_path.write_text(out_html)
    print(f"Wrote standalone viewer: {out_path}")


if __name__ == "__main__":
    main()
