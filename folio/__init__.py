"""Folio: drag books into a tier list. Stdlib only (Python 3.11)."""

from __future__ import annotations

import os
from pathlib import Path

__version__ = "0.1.0"

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
STATE_DIR = Path(os.environ.get("FOLIO_STATE") or (ROOT / "folio" / "state"))
DB_PATH = STATE_DIR / "folio.sqlite"
COVER_DIR = STATE_DIR / "covers"

HOST = "127.0.0.1"
PORT = int(os.environ.get("FOLIO_PORT", "5008"))
