#!/usr/bin/env python3
"""Kilo CLI -> rows/kilo.json. Kilo is an OpenCode fork with the same SQLite schema:
${XDG_DATA_HOME:-~/.local/share}/kilo/kilo.db (session, message, part). See opencode.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import opencode  # noqa: E402

if __name__ == '__main__':
    opencode.main('kilo', 'Kilo')
