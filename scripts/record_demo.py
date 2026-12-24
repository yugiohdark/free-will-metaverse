#!/usr/bin/env python3
"""Record an already-running localhost dashboard. Never starts agents or goes live.

Example: python scripts/record_demo.py --duration 10 --output dashboard.mp4
Install the package first (pip install -e '.[broadcast]').
"""

import sys

from elsewhere.broadcast import main


if __name__ == "__main__":
    raise SystemExit(main(["record", *sys.argv[1:]]))
