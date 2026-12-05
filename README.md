# Crone FreeDCS MCP

Freier MCP-Server zum Offline-Bearbeiten von DCS-World-Missionen (.miz), gebaut mit FastMCP und pydcs. Nutzt nur öffentliche Bibliotheken und Daten aus deiner eigenen DCS-Installation.

## 1. Aufbau

Prototyp mit denselben Grundbausteinen: **FastMCP + pydcs + Session-Store**, 16 Tools.

```
D:\DCSMCP
├─ pyproject.toml                  uv-Projekt (mcp[cli], pydcs)
├─ src\dcs_mcp_local\server.py     der Server
└─ tests\smoke_client.py           startet den Server über stdio und testet einen kompletten Ablauf
```

Tools: `list_theaters`, `new_miz`, `open_miz`, `save_miz`, `close_miz`, `list_sessions`, `summarize_mission`, `list_groups`, `list_unit_types`, `list_airfields`, `add_vehicle_group`, `add_flight`, `add_waypoint`, `delete_group`, `set_briefing`, `bearing_distance`.

### Einrichten & testen

```powershell
cd D:\DCSMCP; uv sync
```
```powershell
cd D:\DCSMCP; uv run python tests\smoke_client.py
```
```powershell
cd D:\DCSMCP; uv run mcp dev src\dcs_mcp_local\server.py
```
(Der letzte Befehl öffnet den MCP Inspector im Browser zum Durchklicken der Tools; braucht Node.js.)

### In Claude registrieren

Claude Code (nur für dieses Projekt): `.mcp.json.example` nach `.mcp.json` kopieren und den Pfad anpassen. Oder global:

```powershell
claude mcp add dcs-local -- uv --directory D:\DCSMCP run dcs-mcp-local
```

Claude Desktop: in `%APPDATA%\Claude\claude_desktop_config.json` unter `mcpServers` ergänzen:

```json
"dcs-local": {
  "command": "D:\\DCSMCP\\.venv\\Scripts\\dcs-mcp-local.exe",
  "env": { "PYTHONWARNINGS": "ignore" }
}
```

(Ist so eingetragen seit 05.12.2026. Nutzt die EXE aus der venv direkt, damit Claude Desktop `uv` nicht im PATH braucht. Nach Codeänderungen reicht ein Neustart von Claude; nach Änderungen an `pyproject.toml` vorher `uv sync`.)

Danach Claude Desktop über das Tray-Icon komplett beenden und neu starten.

## 2. Ausbau-Fahrplan (in sinnvoller Reihenfolge)

1. **Mehr Lese-/Schreib-Tools auf pydcs-Basis**: Statics, Schiffe, Helikopter, Trigger-Zonen (`m.triggers.add_triggerzone`), Trigger-Regeln (`dcs.triggers`, `dcs.action`, `dcs.condition`), Wetter (`m.weather`), Startzeit, Payloads (`unit.load_pylon` / `load_loadout`), Funk/TACAN-Tasks.
2. **Raw-Lua-Zugriff** als Notausgang: `.miz` ist ein ZIP; die Datei `mission` ist eine Lua-Tabelle. Mit einem kleinen Lua-Table-Parser/Serializer (oder pydcs' `dcs.lua`) lässt sich `get_raw_lua(path)` / `set_raw_lua(path, value)` bauen.
3. **Validierung** (`validate`/`mission_report`): Gruppen-/Einheitennamen eindeutig, Einheiten nicht im Wasser, Client-Frequenzen gültig, Trigger verweisen auf existierende Gruppen/Zonen.
4. **DCS-Installation als Datenquelle**: Pfad über Registry/Steam ermitteln und Lua-Dateien lesen (z. B. `MissionEditor\modules\me_trigrules.lua`, `Scripts\Database\db_countries.lua`, `CoreMods\aircraft\*\` für Payloads, `MissionEditor\data\scripts\templates.lua` für SAM-Site-Vorlagen). Dafür ein Lua-Parser (`lupa` bettet echtes Lua ein und ist am robustesten).
5. **Komfort-Builder**: `create_cap_flight`, `create_sa11_site` usw. als Makros über die Basis-Tools (Task, Route, Loadout, Formation in einem Aufruf).
6. **Terrain-Analyse** (der aufwendigste Teil): Höhen braucht man pro Karte. Optionen: (a) Höhenraster einmalig aus DCS selbst exportieren – ein Mission-Script, das `land.getHeight`/`land.getSurfaceType` über ein Raster abtastet und per `io` in eine Datei schreibt (dazu `io`/`lfs` in `Scripts\MissionScripting.lua` freigeben); (b) öffentliches DEM (SRTM/Copernicus) mit `pyproj` in die Transversal-Mercator-Projektion der Karte umrechnen – ungenauer, weil DCS-Gelände vom echten abweicht. Darauf LOS/Viewshed mit `numpy`.
7. **Optional live**: Ein Hook-Script in `Saved Games\DCS\Scripts\Hooks\` mit TCP-Socket (wie DCS-gRPC oder Tacview-Export), um im laufenden Sim Einheiten abzufragen – das kann das kommerzielle Produkt bewusst **nicht**.
8. **Verteilen**: `uv tool install .` reicht lokal; für eine EXE wie beim Original `nuitka --standalone --onefile` oder PyInstaller.

### Getestet (05.12.2026)

`tests\smoke_client.py` legt über stdio eine Caucasus-Mission an (F/A-18C-Client-Flug ab Batumi, MiG-29S-Luftstart, 4× T-72B, Wegpunkt, Briefing), speichert sie nach `tests\out\smoke_test.miz` und lädt sie wieder. Gegenprobe: Das kommerzielle dcs-mcp öffnet diese Datei und `validate` meldet `ok: true`, keine Warnungen.

Dabei sichtbar: dcs-mcp meldet beim Öffnen „unmodelled_keys“ – Schlüssel in der Datei, die pydcs' Objektmodell nicht kennt und die es beim Speichern selbst wieder einsetzt. Das Original ist also pydcs plus eine Erhaltungsschicht, damit beim Bearbeiten fremder Missionen nichts verloren geht. Diese Schicht fehlt im Prototyp.

## 3. Bekannte Grenzen von pydcs

- **Koalitions-Standard**: Eine neue pydcs-Mission setzt z. B. Ukraine auf Rot und Schweden auf Blau, nicht wie der aktuelle Mission Editor. Für ME-konforme Koalitionen `MissionEditor\data\scripts\default_coalitions.lua` aus der DCS-Installation lesen.
- **Datenverlust beim Round-Trip**: Was pydcs nicht modelliert, fällt beim Speichern einer fremden Mission weg (siehe oben). Vor dem Bearbeiten wichtiger Missionen eine Kopie anlegen.

- Datenstand hängt an der pydcs-Version; neue DCS-Module fehlen evtl. bis zum nächsten Release (`uv lock --upgrade-package pydcs`).
- Es repariert nicht alles, was der Mission Editor beim Speichern korrigiert – nach dem Speichern die Mission einmal im ME öffnen und prüfen.
- Mod-Flugzeuge kennt pydcs nicht; dafür müsste man eigene Unit-Type-Klassen registrieren (das Original holt sie per Hook aus DCS).
