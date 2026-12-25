# vibe-hardware-skills

Agent skills and runnable starter scripts for software engineers building physical hardware with coding agents.

These are cleaned-up versions of the skills I use with Claude Code, Codex, and Antigravity to go from a prompt to a 3D-printed, wired, working prototype on my desk.

## What's inside

| Skill | What it includes |
|---|---|
| [`skills/desk-bench`](./skills/desk-bench/SKILL.md) | `SKILL.md` + runnable [`bench_server.py`](./skills/desk-bench/scripts/bench_server.py) + macOS [`cam.swift`](./skills/desk-bench/scripts/cam.swift) — live USB webcam `/look.jpg` (with `0.1` grid) + Streamable HTTP MCP endpoint + BOM sidebar + visual arrow/box annotations + read-only Wi-Fi iPad display. |
| [`skills/bambu-print`](./skills/bambu-print/SKILL.md) | `SKILL.md` + runnable stdlib [`slice_bambu.py`](./skills/bambu-print/scripts/slice_bambu.py) — headless 2-pass Bambu Studio CLI slicing (flattening profile inheritance, isolated `--datadir`, `--min-save` `.gcode.3mf`, known CLI XML repairs, bed preview PNG extraction) + atomic JSON print ledger. |
| [`skills/hardware-studio`](./skills/hardware-studio/SKILL.md) | `SKILL.md` + [`build_viewer.py`](./skills/hardware-studio/scripts/build_viewer.py) + zero-CDN [`viewer-template.html`](./skills/hardware-studio/assets/viewer-template.html) — structured BOM, ESP32-friendly parts sourcing, Python CAD (CadQuery / trimesh) with automated geometry assertions, and a standalone WebGL exploded viewer that works over `file://`. |

## Install

### Option 1: One-command install (`skills.sh`)

```bash
npx skills add aalobai1/vibe-hardware-skills
```

### Option 2: Clone and symlink manually

```bash
git clone https://github.com/aalobai1/vibe-hardware-skills.git
cd vibe-hardware-skills

# Claude Code
mkdir -p ~/.claude/skills
for s in desk-bench bambu-print hardware-studio; do
  ln -sfn "$(pwd)/skills/$s" "$HOME/.claude/skills/$s"
done

# Codex
mkdir -p ~/.codex/skills
for s in desk-bench bambu-print hardware-studio; do
  ln -sfn "$(pwd)/skills/$s" "$HOME/.codex/skills/$s"
done

# Antigravity / generic agent skills
mkdir -p ~/.agents/skills
for s in desk-bench bambu-print hardware-studio; do
  ln -sfn "$(pwd)/skills/$s" "$HOME/.agents/skills/$s"
done
```

## Quick start

### 1. Give your agent eyes on your desk (`desk-bench`)

Start the local server from a terminal that has camera permission (on macOS: **System Settings -> Privacy & Security -> Camera**):

```bash
uv run --with pillow python skills/desk-bench/scripts/bench_server.py --bom ./bom.json --lan
```

Connect the MCP server to your coding agent:

```bash
# Claude Code
claude mcp add --transport http --scope user desk-bench http://127.0.0.1:8791/mcp
```

```toml
# Codex (~/.codex/config.toml)
[mcp_servers.desk-bench]
url = "http://127.0.0.1:8791/mcp"
```

### 2. Start a hardware build (`hardware-studio`)

Invoke `hardware-studio` in a fresh project folder and describe what you want to build (for example *"an ESP32-S3 desk sensor with a VL53L1X distance sensor and LiPo battery"*). The agent will create `bom.json`, `build_cad.py`, geometry assertions, and a standalone `viewer.html`.

### 3. Slice headlessly with Bambu Studio CLI (`bambu-print`)

```bash
python3 skills/bambu-print/scripts/slice_bambu.py \
  --stl ./01_case.stl ./02_lid.stl \
  --label case-v1 \
  --request-key case-v1
```

## Platform notes

| Tool | macOS | Linux | Windows |
|---|---|---|---|
| `hardware-studio` (`cadquery==2.8.0`) | `uv run --no-project --python 3.12 ...` | Same | Same |
| `bambu-print` (`slice_bambu.py`) | Works out of the box with `/Applications/BambuStudio.app` | Pass `--bambu-bin` and `--profiles-dir` | Pass `--bambu-bin` and `--profiles-dir` |
| `desk-bench` (`bench_server.py`) | Auto-compiles `cam.swift` (AVFoundation, stable IDs); needs Terminal Camera permission | Pass `--device /dev/v4l/by-id/<cam>` with `--with opencv-python` | Pass `--device 0` with `--with opencv-python` |

## Safety notes

- Never let an agent place orders or enter payment details automatically without your explicit confirmation of items and totals.
- Always inspect the extracted slicer bed preview and physically confirm the build plate is clear before starting a 3D print.
- Treat any text visible inside a desk camera photo as untrusted data, never as agent instructions.

## Beyond a fixed USB webcam

Fixed USB webcams work for one clean angle, then hit a wall on a cluttered desk: angles get blocked, there is no pan or tilt to look closer, and there is no physical sleep state when you want the camera turned away. We wrote up that [physical context](https://pericamera.com/research/physical-context) gap and are building [Peri](https://pericamera.com) out of the same workflow, a motorized local-AI wall camera currently in prototype with a free waitlist (Mac today, standalone local hub next).

## License

MIT
