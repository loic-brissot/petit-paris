"""Format codecs from pipeline/src/petit_paris/formats (`_json.py`, `manifest.py`).

The wheel vendors them next to this file (pyproject force-include). In a source checkout
(tests, dev) they are loaded from the pipeline package instead, so there is a single copy in git.
"""

from pathlib import Path

_here = Path(__file__).resolve().parent
if not (_here / "manifest.py").exists():
    __path__.append(str(_here.parents[4] / "pipeline" / "src" / "petit_paris" / "formats"))
