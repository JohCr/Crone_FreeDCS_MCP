# Crone FreeDCS MCP

A free MCP server for offline editing of DCS World missions (.miz). It is built with the MCP Python SDK (`MCPServer`), pydcs, lupa and numpy. It only uses public libraries plus data from your own DCS installation.

**185 tools.** They cover all 171 tool names of the commercial dcs-mcp server, plus 14 of our own: `add_train`, `bearing_distance`, `build_terrain_export_miz`, `import_terrain_export`, `list_terrain_tiles`, `list_drawing_icons`, `list_task_types`, `list_trigger_vocabulary`, `list_triggers`, `list_weather_presets`, `register_mod_types`, `list_mod_types`, `mod_export_status`, `set_transportable`.

Mod aircraft work too. A DCS hook exports their full definitions, and missions with unknown mod units still open and save without losing anything (section 4).

## 1. Layout

```
Crone_FreeDCS_MCP
├─ pyproject.toml                     uv project (mcp[cli], pydcs, lupa, global-land-mask, numpy)
├─ src/dcs_mcp_local/
│  ├─ core.py        server object, session store, position/group helpers, reading/writing Lua tables
│  ├─ paths.py       DCS installation (env DCS_INSTALL, stored path, registry/Steam, default folders), Saved Games
│  ├─ ed_data.py     reads ED Lua files via lupa: templates.lua, beacons/radios per map, weather presets, default coalitions
│  ├─ mods.py        mod export hook, registering mod types in pydcs, placeholders for unknown types
│  ├─ compat.py      pass-through trigger predicates, dynamic unknown countries, unsupported-map check
│  └─ tools/         one module per area (see below)
└─ tests/
   ├─ test_tools.py     164 steps across all areas, tools called directly
   ├─ smoke_client.py   starts the server over stdio (like Claude does) and runs a full workflow
   ├─ roundtrip.py      opens real missions, saves copies, checks for lost keys
   ├─ test_terrain.py   terrain tools and SAM slope checks against a synthetic export
   ├─ test_features.py  FARP/carrier starts, parking spots, troop lift, SAM options, trains, validate checks
   ├─ test_compat.py    unknown countries, unknown trigger predicates, missing ME defaults, unsupported maps
   └─ test_mods.py      runs the mod hook in Lua against a simulated DCS database, registers and uses the types
```

| Module | Tools (selection) |
|---|---|
| `session` | `new_miz`, `open_miz`, `save_miz`, `close_miz`, `list_sessions`, `list_theaters` |
| `read` | `summarize_mission`, `get_mission_info`, `list_groups`, `get_group`, `get_unit`, `find_groups_*`, `get_route`, `list_unit_types`, `list_airfields`, `list_parking_spots`, `list_runways`, `list_helipads`, `list_tacan_beacons` |
| `geometry` | `distance_between`, `heading_between`, `bearing_distance_from`, `point_from_heading`, `midpoint`, `lerp_point`, `random_point_within`, `point(s)_in_zone` |
| `groups` | add/move/clone/delete vehicles, ships, statics and units; trains; callsigns, liveries, transportable flag, ED templates, coalitions |
| `sites` | `create_sa2/3/5/6/10/11_site`, `create_hawk/patriot/nasams/rapier_site`, `create_ewr`, `create_farp`; terrain check, spacing, launcher count, supply, guard, tree clearing |
| `flights` | `create_*_flight_v2` (CAP, sweep, intercept, escort, strike, SEAD, anti-ship, AWACS, tanker, recon, AFAC …), `create_cas_flight`, `create_transport_flight`, `create_untasked_flight`, `make_troop_transport`; starts and landings at airfields, FARPs and carriers, chosen parking spots |
| `route` | add, change, remove and enable waypoints and tasks |
| `loadouts` | weapons, library loadouts, per-pylon payloads, radio presets, intra-flight frequency |
| `triggers` | zones (circle and polygon), trigger rules with conditions and actions, goals |
| `drawing` | every drawing type of the Mission Editor, clearing layers |
| `mission` | briefing, start time, weather (ED presets), mission options, briefing pictures, kneeboards, resources |
| `warehouses` | airfield warehouses: properties, stock, suppliers |
| `raw` | `get_raw_lua` / `set_raw_lua`, the escape hatch for everything else |
| `terrain` | elevation, water, profile, line of sight, viewshed, land/road/clear-spot search, export pipeline |
| `install` | installation report, setting the path, authoring guide, diagnostic mission |
| `mods` | `install_mod_export`, `mod_export_status`, `register_mod_types`, `list_mod_types`, `remove_mod_export` |
| `report` | `validate`, `mission_report` (see section 5) |

### Preservation layer

pydcs does not model everything a .miz contains. That is why `open_miz` keeps the original Lua tables, and `save_miz` then does the following:

- It restores missing keys from the original, matched by IDs. `preserved_count` and `preserved` in the result show what was restored.
- Unchanged trigger rules get lost fields such as `start_delay` back. Rules you changed stay as they are.
- Zip entries pydcs does not write (kneeboards, scripts, pictures) are carried over.
- It saves atomically through a temporary file.

`open_miz` also accepts missions that were not saved by the Mission Editor (generated or hand-written files) as well as older or newer ED missions. In a temporary copy it repairs what pydcs cannot read but DCS accepts:

- Lua formatting pydcs' parser does not understand, for example `{ airports = {} }`. These files are re-read with real Lua.
- Missing defaults the ME always writes, such as `formation_template` on waypoints, the difficulty block in options, or missing defaults on older triggers and tasks (`clearview`, `value`, `groupName`, `altitude`, `horzAlignment`, etc.).
- Briefing and message texts written inline instead of as dictionary keys.
- Trigger actions and conditions pydcs does not know: kept verbatim with all parameters and their original Lua calls in `trig`/`result`.
- Country IDs newer than pydcs: registered dynamically as minimal placeholders and listed under `unknown_countries`.

The result lists every repair under `repaired_lua_files`.

## 2. Setup and tests

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13+.

```powershell
uv sync
```
```powershell
uv run python tests\test_tools.py
```
```powershell
uv run python tests\smoke_client.py
```
```powershell
uv run python tests\roundtrip.py "C:\path\to\some mission.miz"
```
```powershell
uv run python tests\test_terrain.py
```
```powershell
uv run python tests\test_mods.py
```
```powershell
uv run python tests\test_features.py
```
```powershell
uv run python tests\test_compat.py
```

Run these from the project folder. Test output goes to `tests\out\`, which git ignores.

`uv sync` fails while Claude is running the server, because the EXE in the venv is locked. In that case quit Claude or use `uv run --no-sync …`.

Last results:

- `test_tools`: 164/164.
- `smoke_client`: ok.
- `test_terrain`: 15/15.
- `test_mods`: 21/21.
- `test_features`: 42/42.
- `test_compat`: 26/26.
- `roundtrip`: 0 lost keys across 4 real missions.
- Cross-check: the commercial dcs-mcp validates the test mission as `ok`.

### Registering with Claude

Claude Code, for this project only: copy `.mcp.json.example` to `.mcp.json` and adjust the path. To register it globally instead:

```powershell
claude mcp add dcs-local -- uv --directory C:\path\to\Crone_FreeDCS_MCP run dcs-mcp-local
```

Claude Desktop: add this under `mcpServers` in `%APPDATA%\Claude\claude_desktop_config.json`:

```json
"dcs-local": {
  "command": "C:\\path\\to\\Crone_FreeDCS_MCP\\.venv\\Scripts\\dcs-mcp-local.exe",
  "env": { "PYTHONWARNINGS": "ignore" }
}
```

This uses the EXE from the venv directly, so Claude Desktop does not need `uv` on its PATH. After code changes, **fully quit** Claude Desktop from the tray icon and restart it. After changes to `pyproject.toml`, run `uv sync` first.

## 3. Generating terrain data (once per map)

Without an export, the terrain tools can only roughly tell land from water (`global-land-mask`), and elevations are missing. To get real elevations and surface types from DCS itself:

1. Generate an export mission with `build_terrain_export_miz` (map, center, `radius_km`).
2. In `<DCS>\Scripts\MissionScripting.lua`, temporarily comment out the lines `sanitizeModule('io')` and `sanitizeModule('lfs')` with `--`.
3. Start the mission in DCS and wait until the message "terrain export finished" appears. The data ends up in `Saved Games\DCS\dcs-mcp-local\terrain-export`.
4. **Re-enable both lines in `MissionScripting.lua` right away.** While they are commented out, every mission, including downloaded ones, can read and write files. A DCS update also restores the file.
5. Convert the data into tiles with `import_terrain_export`. They are stored in `%LOCALAPPDATA%\dcs-mcp-local\terrain`. `list_terrain_tiles` shows what is available.

`check_los` and `viewshed` use bare terrain and earth curvature (4/3 radius). They do not account for buildings or trees, which is why `scenery_obstruction` reports "not available".

## 4. Mod aircraft and other unknown unit types

pydcs only knows the unit types it ships with. Mods, and DCS units newer than the pydcs release, are unknown to it. This server handles them in two ways.

**With the export hook (full support):**

1. Run `install_mod_export`. It writes `Saved Games\DCS\Scripts\Hooks\dcs-mcp-local-mod-export.lua`.
2. Start DCS once until the main menu. On every start the hook writes all unit types pydcs does not know to `Saved Games\DCS\dcs-mcp-local\mod-export.json`, including:
   - pylons with their launchers and weapon names,
   - tasks and default task,
   - radio presets, countermeasures and aircraft properties.

   The hook only reads the unit database and never changes anything. With `install_mod_export(one_time=True)` it deletes itself after the first successful run.
3. Run `register_mod_types`, or restart the server, which registers an existing export automatically.

After that, mod aircraft behave like stock ones:

- They can be placed with every flight builder and given tasks.
- Weapons can be set per pylon.
- Loadouts come from the mod's own `UnitPayloads` folder (`list_role_loadouts`, `apply_loadout_from_library`).

`mod_export_status` shows whether the hook ran, when the export was made and whether mods were added or removed since. `list_mod_types` lists the registered types. `remove_mod_export` removes the hook again.

**Without the export (missions still open):** when `open_miz` finds unit types pydcs does not know, it registers minimal placeholder types for them and lists them under `placeholder_types`. Those units, payloads included, are kept and saved unchanged. They just have no weapon or task data for editing.

Verified in DCS: on the first start the hook exported 12 unknown types, which all registered without errors. These were the F-15EX V3 mod variants (15 pylons, all tasks, mod weapons such as AMBER and AIM-260A, the mod's own loadouts) and 8 Chinese Asset Pack units that are newer than pydcs. If the hook fails, the error is in `Saved Games\DCS\dcs-mcp-local\mod-export-status.json`.

## 5. Flights, troop lifts, air defense, trains and checks

**Where a flight starts and lands.** Every flight builder takes `airfield` for a ground start. It can be:

- an airfield (`list_airfields`),
- a FARP or helipad (`list_helipads`), for helicopters,
- a ship with a deck, such as a carrier; planes can only start from those.

`parking_ids` places the aircraft on chosen spots (ids from `list_parking_spots`, one per aircraft). A spot that does not exist, is taken or does not fit the type is refused. `land_at` and `add_waypoint(waypoint_type="land", airfield=...)` accept the same three kinds of places.

**Troop lift.** `make_troop_transport` wires an AI helicopter lift: a pickup waypoint (Embarking) and a drop waypoint (Disembarking) on the helicopter, plus a wait point (EmbarkToTransport) for each troop group. `create_transport_flight(embark_group=...)` builds the helicopter and the lift in one call.

The task layout follows what ED's own shipped missions write:

- `groupsForEmbarking` uses 1-based keys.
- `distribution` maps the lead unit to the troop groups, with `distributionFlag` off.
- There is no troop-side DisembarkFromTransport.

The helicopter lands `landing_offset_m` from the troops, inside their `pickup_radius`, because the AI balks at landing right on top of them. `set_transportable` sets only the editor's "Transportable" checkbox, which player helicopters need for loading troops through the F10 menu.

**SAM sites and EWR.** The site builders take these options:

- `spacing_factor` scales the distances between units.
- `launcher_count` lays the launchers out again, evenly on a circle.
- `with_supply` adds a supply truck to the group.
- `clear_trees` adds a zone over the site and a trees-only "Remove scene objects" action. All sites share one "Tree clearing" trigger. It is off by default, as in the editor.
- `create_ewr(with_guard=True)` adds a Shilka (red) or Vulcan (blue) to the radar's group.

`terrain_check` is on by default. It refuses a site that stands on water or on a slope steeper than `slope_threshold_deg`. Slopes need terrain tiles (section 3); without them only water is checked, coarsely. The result lists the components, `footprint_m` and the terrain findings.

**Trains.** `add_train` places a train the way ED's missions store one: a single unit of type `Train` with its cars in order. `list_unit_types("train")` lists the locomotives and wagons. Every waypoint is "On Railroads", and new ones keep the previous speed. DCS moves the train onto the nearest railway when the mission runs. This server has no railway data, so give positions on a railway you know. Maps without railways (Afghanistan, Marianas) refuse trains.

**validate** also reports:

| Check | Severity |
|---|---|
| Group more than 100 km outside the map | warning |
| Livery that is not installed (DCS, CoreMods, Mods and Saved Games are scanned) | warning |
| Aircraft starting with an empty tank | warning |
| Invalid laser code (1111–1788) or negative fuze delay in the weapon settings | error |
| Setting keys that no loadout of that weapon uses | warning |
| Lua syntax error in a DO SCRIPT, DO SCRIPT FILE or the init script (compiled with Lua 5.1 like DCS, not run) | error |

`mission_report` lists each flight's starting fuel (kg and percent of the tank).

The map extent combines pydcs' map bounds with the box around all airfields, because pydcs' bounds are wrong for several maps. The checks were run against 400 missions ED ships. After tuning they raise no false alarms there, but they do flag livery names in older ED missions that the current install no longer has.

## 6. Known limitations

- **Terrain** is only available after the export (section 3).
- **Warehouse stock**: `set_warehouse_inventory` only changes entries that already have a `wsType`. Add new weapons in the ME or with `set_raw_lua`.
- **Coalitions**: a new pydcs mission assigns countries differently from the current Mission Editor. Use `set_country_coalition` to adjust.
- **Data version**: unit and weapon data depends on the pydcs version. New modules may be missing until the next release (`uv lock --upgrade-package pydcs`).
- **ME fixes**: the server does not repair everything the Mission Editor corrects when saving. Open finished missions once in the ME and check them.
- **Older ED missions**: unknown country IDs, unknown trigger actions/conditions, and missing Mission Editor defaults are handled automatically by `open_miz` and preserved on save; only missions on maps that pydcs does not support yet (such as `Iraq`, which has no terrain or projection data in pydcs) still fail to open, with a clear error message naming the unsupported map.
- **Trains**: no railway data. DCS snaps a train to the nearest railway, however far away that is.
- **No live access**: the server only edits files and has no connection to the running sim, just like the original.
- **Backups**: make a copy of important missions before editing them. The preservation layer has been tested on real missions, but not on every possible one.

## License

See [LICENSE](LICENSE).
