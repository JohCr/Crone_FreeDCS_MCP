"""Öffnet eine vorhandene .miz, speichert sie unverändert als Kopie und zählt Schlüssel, die verloren gingen.

Aufruf: uv run python tests/roundtrip.py <pfad.miz> [...]   (die Originale werden nie überschrieben)
"""
import sys
import zipfile
from pathlib import Path

from dcs_mcp_local import tools  # noqa: F401
from dcs_mcp_local.core import read_miz_tables
from dcs_mcp_local.tools import session

OUT = Path(__file__).resolve().parent / "out"


def by_name(d):
    """Länderlisten nach Namen statt Index vergleichen (pydcs schreibt alle Länder, sortiert)."""
    if isinstance(d, dict) and d and all(isinstance(v, dict) and "name" in v and "id" in v for v in d.values()):
        return {v["name"]: v for v in d.values()}
    return d


def missing(a, b, path=""):
    out = []
    a, b = by_name(a), by_name(b)
    if isinstance(a, dict) and isinstance(b, dict):
        for k, v in a.items():
            if k not in b:
                out.append(f"{path}.{k}")
            else:
                out += missing(v, b[k], f"{path}.{k}")
    return out


for src in sys.argv[1:]:
    mid = session.open_miz(src)["mission_id"]
    dst = OUT / f"roundtrip_{Path(src).stem}.miz"
    res = session.save_miz(mid, str(dst))
    a, b = read_miz_tables(src), read_miz_tables(str(dst))
    lost = [p for t in a for p in missing(a[t], b.get(t, {}), t)]
    za, zb = set(zipfile.ZipFile(src).namelist()), set(zipfile.ZipFile(dst).namelist())
    print(f"{Path(src).name}: restored={res['preserved_count']} lost_keys={len(lost)} "
          f"files_missing={sorted(za - zb)} carried={len(res['files_carried_over'])}")
    for p in lost[:15]:
        print("   lost:", p)
    session.close_miz(mid)
