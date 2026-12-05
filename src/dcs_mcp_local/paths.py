"""Wo liegen DCS, Saved Games und unsere eigenen Daten?"""

from __future__ import annotations

import os
import re
from pathlib import Path

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "dcs-mcp-local"
_STORED = DATA_DIR / "dcs-install-path.txt"


def data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def _is_install(p: Path) -> bool:
    return (p / "bin").is_dir() or (p / "bin-mt").is_dir()


def candidates() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def add(src: str, p: str | Path | None):
        if p and _is_install(Path(p)) and all(Path(c["path"]) != Path(p) for c in out):
            out.append({"source": src, "path": str(Path(p))})

    if os.environ.get("DCS_INSTALL"):
        add("environment variable DCS_INSTALL", os.environ["DCS_INSTALL"])
    if _STORED.exists():
        add("stored path", _STORED.read_text(encoding="utf-8").strip())
    try:
        from dcs.installation import get_dcs_install_directory
        add("registry/steam (pydcs)", get_dcs_install_directory().rstrip("\\/"))
    except Exception:
        pass
    for guess in (r"C:\Program Files\Eagle Dynamics\DCS World", r"C:\Program Files\Eagle Dynamics\DCS World OpenBeta",
                  r"C:\Program Files (x86)\Steam\steamapps\common\DCSWorld"):
        add("default folder", guess)
    return out


def install_dir() -> Path | None:
    c = candidates()
    return Path(c[0]["path"]) if c else None


def require_install() -> Path:
    p = install_dir()
    if p is None:
        raise ValueError("Keine DCS-Installation gefunden. set_dcs_install_path setzt den Pfad.")
    return p


def store_install(path: str) -> None:
    if not _is_install(Path(path)):
        raise ValueError(f"'{path}' sieht nicht wie eine DCS-Installation aus (kein bin-Ordner).")
    data_dir()
    _STORED.write_text(path, encoding="utf-8")


def forget_install() -> bool:
    if _STORED.exists():
        _STORED.unlink()
        return True
    return False


def saved_games_dir() -> Path:
    try:
        from dcs.installation import get_dcs_saved_games_directory
        p = Path(get_dcs_saved_games_directory())
        if p.exists():
            return p
    except Exception:
        pass
    home = Path(os.environ.get("USERPROFILE", Path.home()))
    for name in ("DCS", "DCS.openbeta"):
        if (home / "Saved Games" / name).exists():
            return home / "Saved Games" / name
    return home / "Saved Games" / "DCS"


def missions_dir() -> Path:
    return saved_games_dir() / "Missions"


def dcs_version() -> str | None:
    root = install_dir()
    if root is None:
        return None
    for f in ("autoupdate.cfg",):
        cfg = root / f
        if cfg.exists():
            m = re.search(r'"version"\s*:\s*"([^"]+)"', cfg.read_text(encoding="utf-8", errors="ignore"))
            if m:
                return m.group(1)
    exe = root / "bin" / "DCS.exe"
    if exe.exists():
        try:
            import ctypes
            size = ctypes.windll.version.GetFileVersionInfoSizeW(str(exe), None)
            buf = ctypes.create_string_buffer(size)
            ctypes.windll.version.GetFileVersionInfoW(str(exe), 0, size, buf)
            ptr, ln = ctypes.c_void_p(), ctypes.c_uint()
            ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln))
            ms, ls = ctypes.cast(ptr.value + 8, ctypes.POINTER(ctypes.c_uint32))[0:2]
            return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
        except Exception:
            return None
    return None
