#!/usr/bin/env python3
"""CLI del moodboard (DDR-001/002). Ejecutar siempre con el venv: .venv/bin/python tools/moodboard.py."""

import sys

from mb.cli import main

if __name__ == "__main__":
    sys.exit(main())
