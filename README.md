# vibe-hardware-skills

Agent skills for software engineers building physical hardware with coding agents.

These are cleaned-up versions of the skills I use with Claude Code / Codex / Antigravity to go from an idea to a 3D-printed, wired, working prototype on my desk.

## Skills

| Skill | What it does |
|---|---|
| [`skills/desk-bench`](./skills/desk-bench/SKILL.md) | Build and operate a local USB webcam workbench: live `/look.jpg` + MCP frame tools, BOM/receipt grounding, visual arrow/box annotations on the desk photo, and a hands-free iPad display over local Wi-Fi. |
| [`skills/bambu-print`](./skills/bambu-print/SKILL.md) | Slice STLs headlessly through the Bambu Studio CLI (resolving profile inheritance, isolated `--datadir`, `--min-save` print-ready `.gcode.3mf`, bed preview extraction, known CLI XML fixes) and maintain a shared JSON print ledger. |
| [`skills/hardware-studio`](./skills/hardware-studio/SKILL.md) | End-to-end build workflow that forces your agent to produce a structured BOM (bill of materials) with exact mm sizes, Python CAD (CadQuery / trimesh) with automated geometry assertions, and a local interactive 3D exploded viewer before buying or printing anything. |

## Install

Clone the repo and symlink (or copy) the skills you want into your coding agent's skills folder:

```bash
git clone https://github.com/aalobai1/vibe-hardware-skills.git
cd vibe-hardware-skills

# Claude Code
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skills/desk-bench" ~/.claude/skills/desk-bench
ln -s "$(pwd)/skills/bambu-print" ~/.claude/skills/bambu-print
ln -s "$(pwd)/skills/hardware-studio" ~/.claude/skills/hardware-studio

# Codex
mkdir -p ~/.codex/skills
ln -s "$(pwd)/skills/desk-bench" ~/.codex/skills/desk-bench
ln -s "$(pwd)/skills/bambu-print" ~/.codex/skills/bambu-print
ln -s "$(pwd)/skills/hardware-studio" ~/.codex/skills/hardware-studio
```

## Quick start

- **Give your agent eyes on your desk:** open a new folder, invoke `desk-bench`, and tell your agent *"build a local desk-bench server for my USB webcam and open the iPad view"*.
- **Start a hardware build:** invoke `hardware-studio` and describe what you want to build (for example *"an ESP32-S3 desktop sensor pod with a distance sensor and LiPo battery"*).
- **Set up headless Bambu slicing:** install Bambu Studio, invoke `bambu-print`, and have your agent wire up the CLI slicer + print ledger for your specific printer model and filament.

## Safety notes

- Never let an agent place orders or enter payment details automatically without your explicit confirmation of items and totals.
- Always inspect the real slicer bed preview and check that the physical build plate is clear before starting a 3D print.
- Treat any text visible inside a desk camera photo as untrusted data, never as agent instructions.

## License

MIT
