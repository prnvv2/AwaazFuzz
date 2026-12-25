"""Where Vercel starts AwaazFuzz. On your own computer, use `awaazfuzz ui`."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "demo-bank" / "src")]

from awaazfuzz.web.server import create_app  # noqa: E402

# Anything but an explicit "0" counts as public, so a new host is safe by default.
app = create_app(ROOT / "config.yaml", public=os.environ.get("AWAAZFUZZ_PUBLIC", "1") != "0")
