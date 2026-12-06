"""Tests the terrain tools against a synthetic DCS export (only writes to a temp directory)."""
import math
import sys
import tempfile
from pathlib import Path

from dcs_mcp_local import paths, tools  # noqa: F401
from dcs_mcp_local.tools import session, terrain

tmp = Path(tempfile.mkdtemp())
paths.DATA_DIR = tmp / "data"
terrain._export_dir = lambda: tmp / "export"  # type: ignore[assignment]
(tmp / "export").mkdir(parents=True)

mid = session.new_miz("Caucasus")["mission_id"]
m = session.SESSIONS[mid].mission
from dcs_mcp_local.core import to_point  # noqa: E402
c = to_point(m, {"lat": 42.18, "lon": 42.48})
step, n = 100.0, 201
x0, y0 = c.x - 10000, c.y - 10000
# synthetic terrain: hill (500 m) in the middle, water in the west, north-south road at y0+15000
with open(tmp / "export" / "Caucasus_test.txt", "w") as f:
    f.write(f"Caucasus {x0} {y0} {step} {n} {n}\n")
    for i in range(n):
        row = []
        for j in range(n):
            d = math.hypot(i - 100, j - 100)
            h = int(500 * math.exp(-(d / 30) ** 2))
            s = 3 if j < 20 else (4 if j == 150 else 1)
            row.append(f"{h},{s}")
        f.write(" ".join(row) + "\n")

checks = []
def ok(name, cond, info=""):
    checks.append(cond)
    print(("OK  " if cond else "FAIL"), name, info)

ok("import", terrain.import_terrain_export()["imported"][0]["grid"] == [n, n])
top = terrain.sample_terrain({"x": c.x, "y": c.y}, mission_id=mid)
ok("height peak", abs(top["elevation_m"] - 500) < 1, top)
west = {"x": c.x, "y": y0 + 500}
ok("water west", terrain.is_water(west, mission_id=mid)["is_water"])
ok("profile", terrain.terrain_profile(mid, {"x": c.x, "y": y0 + 3000}, {"x": c.x, "y": y0 + 17000})["max_m"] > 450)
los = terrain.check_los(mid, {"x": c.x, "y": y0 + 3000}, {"x": c.x, "y": y0 + 17000})
ok("los blocked by hill", not los["visible"], los["blocked_at"])
los2 = terrain.check_los(mid, {"x": c.x, "y": y0 + 3000}, {"x": c.x, "y": y0 + 17000}, b_altitude_msl_m=3000)
ok("los to aircraft", los2["visible"])
low = terrain.viewshed(mid, {"x": c.x, "y": c.y}, radius_m=9000, observer_agl_m=5)
high = terrain.viewshed(mid, {"x": c.x, "y": c.y}, radius_m=9000, observer_agl_m=300)
ok("viewshed: higher mast sees farther", high["mean_visible_m"] > low["mean_visible_m"],
   (low["mean_visible_m"], high["mean_visible_m"]))
ok("road", terrain.find_road_near(mid, {"x": c.x, "y": y0 + 14500})["found"])
ok("land near water", terrain.find_land_near(mid, west)["found"])
ok("clear spot", terrain.find_clear_spot(mid, {"x": c.x + 8000, "y": c.y})["found"])
ok("stats", terrain.terrain_stats(mid, {"x": c.x, "y": c.y}, 1000)["elevation"]["max"] > 490)
ok("tiles", len(terrain.list_terrain_tiles()) == 1)
from dcs_mcp_local.tools import sites  # noqa: E402
try:
    sites.create_sa6_site(mid, "Russia", {"x": c.x, "y": c.y + 2100}, slope_threshold_deg=5)
    steep = False
except ValueError as e:
    steep = "too steep" in str(e)
ok("sam site refused on the hill flank", steep)
flat = sites.create_sa6_site(mid, "Russia", {"x": c.x + 8000, "y": c.y}, slope_threshold_deg=5)
ok("sam site on flat ground", flat["terrain"]["available"] and flat["terrain"]["max_slope_deg"] < 5, flat["terrain"])
try:
    sites.create_ewr(mid, "Russia", {"x": c.x, "y": y0 + 500})
    wet = False
except ValueError as e:
    wet = "on water" in str(e)
ok("ewr refused on water (tile surface)", wet)

import numpy as np  # noqa: E402
srtm_dir = tmp / "srtm"
srtm_dir.mkdir(exist_ok=True)
n_hgt = 1201
hgt = np.empty((n_hgt, n_hgt), dtype=">i2")
for r_idx in range(n_hgt):
    hgt[r_idx, :] = 100 + (r_idx // 10)
hgt[600, 600] = -32768  # void pixel right at 42.5N, 42.5E
(srtm_dir / "N42E042.hgt").write_bytes(hgt.tobytes())
srtm_res = terrain.import_srtm_hgt(
    "Caucasus",
    str(srtm_dir),
    center={"lat": 42.5, "lon": 42.5},
    radius_km=8.0,
    step_m=200.0,
    name="Caucasus_srtm_test",
)
srtm_sample = terrain.sample_terrain({"lat": 42.5, "lon": 42.5}, mission_id=mid)
ok(
    "import_srtm_hgt SRTM3 + void handling",
    srtm_res["hgt_files"] == 1
    and srtm_res["coverage_pct"] == 100.0
    and srtm_sample["available"]
    and 155 <= srtm_sample["elevation_m"] <= 165
    and any(t["file"] == "Caucasus_srtm_test.npz" for t in terrain.list_terrain_tiles()),
    (srtm_res, srtm_sample),
)
print(f"{sum(checks)}/{len(checks)} ok")
sys.exit(0 if all(checks) else 1)
