#!/usr/bin/env python3
"""Build swarm-in-gemini.zip (including built-in specialist skills/) for direct upload to Gemini Skills."""

from __future__ import annotations

import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_ZIP = ROOT / "swarm-in-gemini.zip"
SKILL_FILES = ["SKILL.md", "swarm.py", "monitor.md", "README.txt"]
SKILLS_DIR = ROOT / "skills"


def build() -> pathlib.Path:
    count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in SKILL_FILES:
            src = ROOT / fname
            if not src.exists():
                raise FileNotFoundError(f"Missing required skill file: {src}")
            zf.write(src, arcname=fname)
            count += 1
        if SKILLS_DIR.exists() and SKILLS_DIR.is_dir():
            for fp in sorted(SKILLS_DIR.rglob("*")):
                if fp.is_file():
                    rel = fp.relative_to(ROOT).as_posix()
                    zf.write(fp, arcname=rel)
                    count += 1
    print(f"Built {OUT_ZIP} ({OUT_ZIP.stat().st_size} bytes, {count} files)")
    return OUT_ZIP


if __name__ == "__main__":
    build()
