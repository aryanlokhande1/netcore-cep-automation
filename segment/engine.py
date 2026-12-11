"""Makes the deterministic script engine's modules importable (netcore, run, result, campaign).

The engine is reused unchanged: login, browser settings, execution tracing and its exceptions.
It is /opt/netcore/script in the image and engines/script in the repository.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = next((p for p in (Path(os.environ.get("NETCORE_SCRIPT_DIR", "/nonexistent")), ROOT / "script",
                        ROOT / "engines" / "script") if (p / "netcore.py").is_file()), ROOT / "script")
VIEWER = ROOT / "viewer"                # explore.py: the sanitized page capture

for _path in (DIR, VIEWER):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
