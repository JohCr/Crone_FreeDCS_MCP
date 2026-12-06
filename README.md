# Crone FreeDCS MCP

A free MCP server for offline editing of DCS World missions (.miz). It is built with the MCP Python SDK (`MCPServer`), pydcs, lupa and numpy. It only uses public libraries plus data from your own DCS installation.

**193 tools.** They cover all 171 tool names of the commercial dcs-mcp server, plus 22 of our own: `add_script_file`, `add_train`, `apply_default_coalitions`, `bearing_distance`, `build_terrain_export_miz`, `configure_carrier`, `import_srtm_hgt`, `import_terrain_export`, `list_terrain_tiles`, `list_drawing_icons`, `list_task_types`, `list_trigger_vocabulary`, `list_triggered_actions`, `list_triggers`, `list_weather_presets`, `register_mod_types`, `list_mod_types`, `mod_export_status`, `remove_triggered_action`, `set_bullseye`, `set_init_script`, `set_transportable`.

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
│  ├─ compat.py      pass-through trigger predicates, dynamic unknown countries, Extended F10 ForcedOptions, Iraq & MarianaIslandsWWII map support
│  └─ tools/         one module per area (see below)
└─ tests/
   ├─ test_tools.py     164 steps across all areas, tools called directly
   ├─ smoke_client.py   starts the server over stdio (like Claude does) and runs a full workflow
   ├─ roundtrip.py      opens real missions, saves copies, checks for lost keys
   ├─ test_terrain.py   terrain tools, offline SRTM .hgt import, and SAM slope checks against synthetic data
   ├─ test_mods.py      runs the mod hook in Lua against a simulated DCS database, registers and uses the types
   ├─ test_features.py  FARP/carrier starts, parking spots, troop lift, SAM options, trains, validate checks
   ├─ test_compat.py    unknown countries, unknown trigger predicates, missing ME defaults, Iraq/MarianaIslandsWWII roundtrips, unknown-map errors
   └─ test_parity.py    DCS 2.9 options/weather (fog2/halo/METAR), carrier ops, scripts, triggered actions, coalitions, beacons/ILS, parity checks
```

| Module | Tools (selection) |
|---|---|
| `session` | `new_miz` (`coalitions='pydcs'\|'me_default'`), `open_miz`, `save_miz`, `close_miz`, `list_sessions`, `list_theaters` |
| `read` | `summarize_mission`, `get_mission_info`, `list_groups`, `get_group` (with `triggered_actions`), `get_unit`, `find_groups_*`, `get_route`, `list_unit_types`, `list_airfields` (ATC MHz + matched ILS), `list_parking_spots`, `list_runways`, `list_helipads`, `list_tacan_beacons` (`beacon_type`, `direction_deg`) |
| `geometry` | `distance_between`, `heading_between`, `bearing_distance_from`, `point_from_heading`, `midpoint`, `lerp_point`, `random_point_within`, `point(s)_in_zone` |
| `groups` | add/move/clone/delete vehicles, ships, statics and units; trains; callsigns, liveries, transportable flag, ED templates, `set_country_coalition`, `apply_default_coalitions`, `configure_carrier` |
| `sites` | `create_sa2/3/5/6/10/11_site`, `create_hawk/patriot/nasams/rapier_site`, `create_ewr`, `create_farp`; terrain check, spacing, launcher count, supply, guard, tree clearing |
| `flights` | `create_*_flight_v2`, `create_cas_flight`, `create_transport_flight`, `create_untasked_flight`, `make_troop_transport`; upfront flyability/radio/terrain validation, radio sync, `uncontrolled`, starts and landings at airfields, FARPs and carriers |
| `route` | add, change, remove and enable waypoints and tasks (including airfield/FARP rebasing and ETA lock) |
| `loadouts` | weapons, library loadouts, per-pylon payloads with settings/restrictions, radio presets, airframe-validated intra-flight frequency |
| `triggers` | zones (circle and polygon), trigger rules with friendly parameter aliases, `add/list/remove_triggered_action`, `set_init_script`, `add_script_file` (Lua 5.1 checked), goals and percentage-attrition counters |
| `drawing` | every drawing type of the Mission Editor, named/hex/dict colors, fonts, index listing/removal, clearing layers |
| `mission` | briefing, start time, `set_bullseye`, weather (ED presets + DCS 2.9+ `fog2`/`halo`/METAR wind), mission options (DCS 2.9 & Extended F10), briefing pictures, kneeboards, `remove_resource(..., force)` |
| `warehouses` | airfield/FARP/ship warehouses: properties, flat/nested stock with `others_amount` & wsType resolution, suppliers |
| `raw` | `get_raw_lua` / `set_raw_lua`, the escape hatch for everything else |
| `terrain` | elevation, water, profile, line of sight, viewshed, land/road/clear-spot search, scenery obstruction, DCS export pipeline & offline `import_srtm_hgt` |
| `install` | installation report, setting the path, authoring guide, F10 overlay & bisection diagnostic mission |
| `mods` | `install_mod_export`, `mod_export_status`, `register_mod_types`, `list_mod_types`, `remove_mod_export` |
| `report` | `validate`, `mission_report` (see section 5) |

### Preservation layer

pydcs does not model everything a .miz contains. That is why `open_miz` keeps the original Lua tables, and `save_miz` then does the following:

- It restores missing keys from the original, matched by IDs. `preserved_count` and `preserved` in the result show what was restored.
- Unchanged trigger rules get lost fields such as `start_delay` back. Rules you changed stay as they are.
- Dangling integer unit/group/zone references in triggers and goals are cleaned up automatically before saving (`repair_dangling=True`, reported in `repaired`), leaving unknown pass-through predicates untouched.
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
```powershell
uv run python tests\test_parity.py
```

Run these from the project folder. Test output goes to `tests\out\`, which git ignores.

`uv sync` fails while Claude is running the server, because the EXE in the venv is locked. In that case quit Claude or use `uv run --no-sync …`.

Last results:

- `test_tools`: 164/164.
- `smoke_client`: ok (193 tools).
- `test_terrain`: 16/16.
- `test_mods`: 22/22.
- `test_features`: 42/42.
- `test_compat`: 30/30.
- `test_parity`: 95/95.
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

Without an export or SRTM tile, the terrain tools can only roughly tell land from water (`global-land-mask`), and elevations are missing. You have two ways to build local elevation tiles:

**Option A — Offline NASA SRTM `.hgt` import (no DCS required):** call `import_srtm_hgt(theater, hgt_paths, center?, radius_km?, step_m?)` with 1" SRTM1 or 3" SRTM3 `.hgt` files. Heights are bilinearly interpolated via the theater's DCS projection (handling voids cleanly) and land/water classification comes from `global-land-mask`.

**Option B — Full export from DCS (elevation, exact surface type, and scenery counts):**

1. Generate an export mission with `build_terrain_export_miz` (map, center, `radius_km`; `include_scenery=True` exports structure density per cell).
2. In `<DCS>\Scripts\MissionScripting.lua`, temporarily comment out the lines `sanitizeModule('io')` and `sanitizeModule('lfs')` with `--`.
3. Start the mission in DCS and wait until the message "terrain export finished" appears. The data ends up in `Saved Games\DCS\dcs-mcp-local\terrain-export`.
4. **Re-enable both lines in `MissionScripting.lua` right away.** While they are commented out, every mission, including downloaded ones, can read and write files. A DCS update also restores the file.
5. Convert the data into tiles with `import_terrain_export`. They are stored in `%LOCALAPPDATA%\dcs-mcp-local\terrain`. `list_terrain_tiles` shows what is available (including `has_scenery`).

Once imported, all terrain tools accept either an open `mission_id` or a standalone `theater=`:

- `check_los` and `viewshed` support `a_height_ref`/`b_height_ref` (`AGL`/`MSL`), configurable refraction `k_factor` (default `4/3`), and per-azimuth `visible_segments`/`masked` in `viewshed`.
- `scenery_obstruction` reports `clear`/`light`/`heavy` density when the tile includes exported scenery counts, and `find_clear_spot` filters by `max_level` and `footprint_m`.
- `terrain_stats` returns `std`, `relief_m`, `water_fraction`, `highest_point` and `lowest_point`; `find_road_near` reports `road_cells_within_radius`.

## 4. Mod aircraft and other unknown unit types

pydcs only knows the unit types it ships with. Mods, and DCS units newer than the pydcs release, are unknown to it. This server handles them in two ways.

**With the export hook (full support):**

1. Run `install_mod_export`. It writes `Saved Games\DCS\Scripts\Hooks\dcs-mcp-local-mod-export.lua`.
2. Start DCS once until the main menu. On every start the hook writes all unit types pydcs does not know to `Saved Games\DCS\dcs-mcp-local\mod-export.json`, including:
   - pylons with their launchers and weapon names,
   - tasks and default task,
   - radio presets, countermeasures and aircraft properties,
   - warehouse wsTypes for aircraft and weapons (`warehouse_wstypes`: `planes`, `helicopters`, `weapons`; used by `set_warehouse_inventory`).

   The hook only reads the unit database and never changes anything. With `install_mod_export(one_time=True)` it deletes itself after the first successful run.
3. Run `register_mod_types`, or restart the server, which registers an existing export automatically.

After that, mod aircraft behave like stock ones:

- They can be placed with every flight builder and given tasks.
- Weapons can be set per pylon.
- Loadouts come from the mod's own `UnitPayloads` folder (`list_role_loadouts`, `apply_loadout_from_library`).

`mod_export_status` shows whether the hook ran, when the export was made and whether mods were added or removed since. `list_mod_types` lists the registered types. `remove_mod_export` removes the hook again.

**Without the export (missions still open):** when `open_miz` finds unit types pydcs does not know, it registers minimal placeholder types for them and lists them under `placeholder_types`. Those units, payloads included, are kept and saved unchanged. They just have no weapon or task data for editing.

Verified in DCS: on the first start the hook exported 12 unknown types, which all registered without errors. These were the F-15EX V3 mod variants (15 pylons, all tasks, mod weapons such as AMBER and AIM-260A, the mod's own loadouts) and 8 Chinese Asset Pack units that are newer than pydcs. If the hook fails, the error is in `Saved Games\DCS\dcs-mcp-local\mod-export-status.json`.

## 5. Flights, troop lifts, air defense, trains, mission options and checks

**Where a flight starts and lands.** Every flight builder takes `airfield` for a ground start. It can be:

- an airfield (`list_airfields`),
- a FARP or helipad (`list_helipads`), for helicopters,
- a ship with a deck, such as a carrier; planes can only start from those.

`parking_ids` places the aircraft on chosen spots (ids from `list_parking_spots`, one per aircraft). A spot that does not exist, is taken or does not fit the type is refused. `land_at`, `add_waypoint(waypoint_type="land", airfield=...)` and `modify_waypoint(index=0, airfield=...)` (flight rebasing) accept the same three kinds of places. Non-zero waypoints (`wp1..N`) default to `ETA_locked=False` and `speed_locked=True` just like the Mission Editor.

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
- `clear_trees` adds a zone over the site and a trees-only "Remove scene objects" action. All sites share one "Tree clearing" trigger. It is off by default for sites, and on by default for air-defence/radar `add_vehicle_group` placements.
- `create_ewr(with_guard=True)` adds a Shilka (red) or Vulcan (blue) to the radar's group.

`terrain_check` is on by default across vehicle, ship and static builders. It refuses land units/statics on water (except amphibious vehicles / offshore oil platforms), ships/offshore statics on land, or ground placements steeper than `slope_threshold_deg`.

**Trains.** `add_train` (and `add_vehicle_group(..., wagons=[...])`) places a train the way ED's missions store one: a single unit of type `Train` with its cars in order. `list_unit_types("train")` lists the locomotives and wagons. Every waypoint is "On Railroads", and new ones keep the previous speed. DCS moves the train onto the nearest railway when the mission runs. This server has no railway data, so give positions on a railway you know. Maps without railways (Afghanistan, Marianas) refuse trains.

**Mission options, weapons, radios, warehouses, groups & drawings.**

- `get_mission_options` / `set_mission_options`: supports Extended F10 View (`f10_view="Extended"` + per-role `f10_view_roles`), DCS 2.9 forced options (`spotting_dots`, `g_warm_up_in_the_air`, `supercarrier_deck_crew`, `supercarrier_1mc`), all option aliases and transactional validation.
- Flight builders (`create_*_flight_v2`, `create_cas_flight`, `create_transport_flight`, `create_untasked_flight`): pre-validate `client` flyability, `frequency_mhz` airframe radio bands, air-start terrain clearance (`terrain_check=True`, >= terrain + 50 m), and airfields/parking/pads before mutating the session; sync `frequency_mhz` to Client radios and support `uncontrolled=True` across all builders.
- `configure_carrier`: configures carrier/LHA TACAN, ICLS, Link4, ACLS, ATC frequency, water-checked `into_wind` BRC/WOD steam leg, and optional `RecoveryTanker` AI flight.
- `set_weather`: supports DCS 2.9+ `fog_mode` (`"off"`/`"auto"`/`"manual"`/`"legacy"`), multi-keyframe `fog_keyframes`, `halo_preset`/`halo_crystals`, `wind_convention="dcs"|"metar"`, and automatic cloud-base clamping when `cloud_base_m` is omitted.
- `set_payload` / `replace_payload`: transactional per-pylon weapon settings (`laser_code`, fuzes), player rearm `restricted` lists and `force=True` warnings.
- `set_intra_flight_frequency` / `set_radio_presets` / `modify_group`: airframe radio-band validation, automatic Client channel sync (including `SetFrequency` waypoint tasks) and transactional preset rollback.
- `set_warehouse_inventory`: flat and nested (`planes`/`helicopters`) aircraft stock, `others_amount`, and automatic `wsType` lookup across mission warehouses and `mod-export.json` (both aircraft and weapons).
- `add_unit_to_group`, `move_group`, `clone_group`, `delete_group`: ME-faithful multi-unit/parking placement, mixed-aircraft flight refusal, `Player`->`Client` & non-flyable warning handling, tail/callsign/task ID remapping, FARP 150 m support-unit co-movement and full cascading deletion cleanup.
- `list_templates`, `add_template_group`: shipped + user (`source`, `<name>-copy` disambiguation) filters (`kind`, `country`, `contains`), both vehicle and ship templates (`placeable`), default template country fallback, `terrain_check` and automatic AD `clear_trees`.
- `add_polygon_zone`, `modify_zone`, `delete_zone`, `add_coalition_attrition_goal`: self-intersection/shape checks, orphan-reference guard, and percentage attrition counters (`percent`, `target_coalition`, `categories`, `count_by="unit"|"group"`).
- Triggers, scripts & resources: friendly trigger aliases (`group`/`action_index`/`file`/`unit` + `unit_id`/`unitid`/`zoneunit`/`groupid`/`zoneid`), `list_triggered_actions`/`remove_triggered_action` (with renumbering and trigger-shift warnings), `get_group` includes `triggered_actions`, Lua 5.1 checked `set_init_script` & `add_script_file`, `remove_resource(..., force=False)` orphan guard, and `save_miz(repair_dangling=True)` cleanup including `AITaskSet` plus automatic waypoint `ETA_locked`/`speed_locked` repair.
- Navigation, bullseye & coalitions: `set_bullseye`, `apply_default_coalitions` & `new_miz(..., coalitions="me_default")`, `list_airfields` ATC MHz (plus `ed_data.radios` fallback) and matched `ils` beacons, and `list_tacan_beacons(beacon_type=...)` with `direction_deg`.
- `drawing`: named colors (`color_name`/`fill_name`), dict RGBA, font validation, oblong `resolution`, and 0-based `index` listing/removal (`renumbered`).

**`validate`, `mission_report` and `build_diagnostic_miz`** also check and visualize:

| Check | Severity |
|---|---|
| Group more than 100 km outside the map | warning |
| Livery that is not installed (DCS, CoreMods, Mods and Saved Games are scanned) | warning |
| Aircraft starting with an empty tank | warning |
| Invalid laser code (1111–1788) or negative fuze delay in the weapon settings | error |
| Setting keys that no loadout of that weapon uses | warning |
| Lua syntax error in a DO SCRIPT, DO SCRIPT FILE or the init script (compiled with Lua 5.1 like DCS, not run) | error |
| ED waypoint ETA/speed lock constraints (flights & multi-waypoint vehicle/ship routes) & unreachable ETAs (`waypoint_lock_invalid`, `waypoint_eta_unreachable`) | error |
| Locked or ETA-derived waypoint speed above airframe `max_speed` (`waypoint_speed_above_max`) | warning |
| Missing `airdrome_id` / `helipad_id` on takeoff or landing waypoint (`missing_airdrome_id`) | error |
| AI ground-start flight with no landing waypoint (`no_landing_waypoint`) | warning |
| Human flight waypoint > 50 m AGL on exported terrain tile (`human_waypoint_above_terrain`) | warning |
| Non-amphibious vehicle route crossing water (`ground_route_water`) / steep slope (`vehicle_steep_slope`) | warning |
| Client flight frequency outside airframe radio bands (`invalid_frequency`) | error |
| FARP service provider > 150 m and <= 500 m (`farp_service_out_of_range` + `farp_services` audit) | warning |
| Broken weapon/aircraft `wsType` in limited or unit warehouse (`warehouse_broken_wstype`) | error |
| Non-start trigger with no conditions (`trigger_no_conditions`) | warning |
| Trigger or init-script file action referencing a missing `mapResource` key (`trigger_missing_resource`) | warning |
| Trigger `AITaskPush` / `AITaskSet` referencing an out-of-range triggered action index (`trigger_missing_triggered_action`) | warning |

`mission_report(detail="full")` also returns all decoded triggers and goals, and `build_diagnostic_miz(overlay=True)` draws groups, routes, zones, triggers and spatial errors/warnings onto the F10 `Author` layer (`_diag.miz`).

The map extent combines pydcs' map bounds with the box around all airfields, because pydcs' bounds are wrong for several maps. The checks were run against 400 missions ED ships. After tuning they raise no false alarms there, but they do flag livery names in older ED missions that the current install no longer has.

## 6. Known limitations

- **Terrain & scenery tiles** come either from offline NASA SRTM `.hgt` elevation tiles (`import_srtm_hgt`, section 3) or from exporting your own DCS maps (`build_terrain_export_miz`, which also adds exact surface types and scenery density). Without a tile, only `global-land-mask` water/land checks are available.
- **Warehouse stock**: `set_warehouse_inventory` resolves `wsType` for new entries from existing warehouses in the mission, `mod-export.json`, dotted-quad `"a.b.c.d"` keys, or an explicit `wsType` dict/list. Unknown weapons with no `wsType` in any of those sources require an explicit `wsType`.
- **Coalitions**: a new pydcs mission assigns countries differently from the current Mission Editor by default (`coalitions="pydcs"`). Pass `coalitions="me_default"` to `new_miz`, call `apply_default_coalitions`, or use `set_country_coalition` to match your ME `default_coalitions.lua`.
- **Data version**: unit and weapon data depends on the pydcs version. New modules may be missing until the next release (`uv lock --upgrade-package pydcs`) or can be imported with `install_mod_export` (section 4).
- **ME fixes**: `save_miz` repairs dangling trigger/goal references (`repair_dangling=True`) and non-zero waypoints default to `ETA_locked=False` like the ME, though the server still does not replicate every Mission Editor save fix. For complex missions, a quick check in the ME is recommended.
- **Older ED missions & newer maps**: unknown country IDs, unknown trigger actions/conditions, missing Mission Editor defaults, and the `Iraq` and `MarianaIslandsWWII` terrains (projected natively in `compat.py`) are handled automatically by `open_miz` and preserved on save; genuinely unsupported maps still fail to open with a clear error message naming the unsupported map.
- **Trains**: no railway data. DCS snaps a train to the nearest railway, however far away that is.
- **No live access**: the server only edits files and has no connection to the running sim, just like the original.
- **Backups**: make a copy of important missions before editing them. The preservation layer has been tested on real missions, but not on every possible one.

## License

See [LICENSE](LICENSE).
