"""DueRadar package initialization and vendor path handling."""
from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
VENDOR_ROOT = PACKAGE_ROOT / "vendor"

if VENDOR_ROOT.exists():
    vendor_path = str(VENDOR_ROOT)
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)

DEFAULT_TIMEZONE_NAME = "Australia/Sydney"

__all__ = ["DEFAULT_TIMEZONE_NAME", "PACKAGE_ROOT", "VENDOR_ROOT"]

