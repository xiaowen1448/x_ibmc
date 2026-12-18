from __future__ import annotations

import sys
from pathlib import Path

from . import config


def package_catalog_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "xibmc" / "catalog"
    return config.BASE_DIR / "xibmc" / "catalog"


def writable_catalog_dir() -> Path:
    if getattr(sys, "frozen", False):
        return config.DATA_DIR / "catalog"
    return package_catalog_dir()
