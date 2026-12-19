#!/usr/bin/env python3
"""Build swarm-in-gemini.zip for direct upload to Gemini Skills."""

from __future__ import annotations

import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_ZIP = ROOT / "swarm-in-gemini.zip"
SKILL_FILES = ["SKILL.md", "swarm.py", "monitor.md", "README.txt"]


def build() -> pathlib.Path:
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in SKILL_FILES:
            src = ROOT / fname
            if not src.exists():
                raise FileNotFoundError(f"Missing required skill file: {src}")
            zf.write(src, arcname=fname)
    print(f"Built {OUT_ZIP} ({OUT_ZIP.stat().st_size} bytes)")
    return OUT_ZIP


if __name__ == "__main__":
    build()
