"""Opens an existing .miz, saves it unchanged as a copy and counts keys that got lost.

Usage: uv run python tests/roundtrip.py <path.miz> [...]   (the originals are never overwritten)
"""
import sys
import zipfile
from pathlib import Path

from dcs_mcp_local import tools  # noqa: F401
from dcs_mcp_local.core import read_miz_tables
from dcs_mcp_local.tools import session

OUT = Path(__file__).resolve().parent / "out"


def by_id(d):
    """Compare index-keyed tables by stable integer ID instead of list position or display name."""
    if isinstance(d, dict) and d and all(isinstance(k, int) for k in d):
        for key in ("groupId", "unitId", "zoneId", "id"):
            if all(isinstance(v, dict) and isinstance(v.get(key), int) and not isinstance(v.get(key), bool)
                   for v in d.values()):
                mapped = {v[key]: v for v in d.values()}
                if len(mapped) == len(d):
                    return mapped
    return d


def missing(a, b, path=""):
    out = []
    a, b = by_id(a), by_id(b)
    if isinstance(a, dict) and isinstance(b, dict):
        for k, v in a.items():
            if k not in b:
                out.append(f"{path}.{k}")
            else:
                out += missing(v, b[k], f"{path}.{k}")
    return out


if __name__ == "__main__":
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
