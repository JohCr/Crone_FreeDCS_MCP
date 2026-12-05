# Crone FreeDCS MCP

Freier MCP-Server zum Offline-Bearbeiten von DCS-World-Missionen (.miz). Gebaut mit dem MCP-Python-SDK (`MCPServer`), pydcs, lupa und numpy. Er nutzt nur öffentliche Bibliotheken und Daten aus deiner eigenen DCS-Installation.

**181 Tools.** Darin enthalten sind alle 171 Tool-Namen des kommerziellen dcs-mcp. Dazu kommen 10 eigene: `bearing_distance`, `build_terrain_export_miz`, `import_terrain_export`, `list_terrain_tiles`, `list_drawing_icons`, `list_task_types`, `list_trigger_vocabulary`, `list_triggers`, `list_weather_presets`, `register_mod_types`.

## 1. Aufbau

```
D:\DCSMCP
├─ pyproject.toml                     uv-Projekt (mcp[cli], pydcs, lupa, global-land-mask, numpy)
├─ src\dcs_mcp_local\
│  ├─ core.py        Server-Objekt, Session-Store, Positions-/Gruppen-Helfer, Lua-Tabellen lesen/schreiben
│  ├─ paths.py       DCS-Installation (Env DCS_INSTALL, gespeicherter Pfad, Registry/Steam, Standardordner), Saved Games
│  ├─ ed_data.py     liest ED-Lua-Dateien per lupa: templates.lua, Beacons/Radio je Karte, Wetter-Presets, Standard-Koalitionen
│  └─ tools\         ein Modul je Bereich (siehe unten)
└─ tests\
   ├─ test_tools.py     164 Schritte quer durch alle Bereiche, direkt aufgerufen
   ├─ smoke_client.py   startet den Server über stdio (wie Claude) und spielt einen Ablauf durch
   ├─ roundtrip.py      öffnet echte Missionen, speichert Kopien, prüft auf verlorene Schlüssel
   └─ test_terrain.py   Gelände-Tools gegen einen synthetischen Export
```

| Modul | Tools (Auswahl) |
|---|---|
| `session` | `new_miz`, `open_miz`, `save_miz`, `close_miz`, `list_sessions`, `list_theaters` |
| `read` | `summarize_mission`, `get_mission_info`, `list_groups`, `get_group`, `get_unit`, `find_groups_*`, `get_route`, `list_unit_types`, `list_airfields`, `list_parking_spots`, `list_runways`, `list_helipads`, `list_tacan_beacons` |
| `geometry` | `distance_between`, `heading_between`, `bearing_distance_from`, `point_from_heading`, `midpoint`, `lerp_point`, `random_point_within`, `point(s)_in_zone` |
| `groups` | Fahrzeuge, Schiffe, Statics, Einheiten hinzufügen/verschieben/klonen/löschen, Callsigns, Lackierungen, Truppentransport, ED-Templates, Koalitionen |
| `sites` | `create_sa2/3/5/6/10/11_site`, `create_hawk/patriot/nasams/rapier_site`, `create_ewr`, `create_farp` |
| `flights` | `create_*_flight_v2` (CAP, Sweep, Intercept, Escort, Strike, SEAD, Antiship, AWACS, Tanker, Recon, AFAC …), `create_cas_flight`, `create_transport_flight`, `create_untasked_flight` |
| `route` | Wegpunkte und Tasks hinzufügen, ändern, entfernen, aktivieren |
| `loadouts` | Waffen, Bibliotheks-Loadouts, Pylon-Payloads, Funk-Presets, Intra-Flight-Frequenz |
| `triggers` | Zonen (Kreis und Polygon), Trigger-Regeln mit Bedingungen und Aktionen, Ziele (Goals) |
| `drawing` | alle Zeichnungsarten des Mission Editors, Layer leeren |
| `mission` | Briefing, Startzeit, Wetter (ED-Presets), Missionsoptionen, Briefing-Bilder, Kneeboards, Ressourcen |
| `warehouses` | Flugplatz-Lager: Eigenschaften, Bestand, Versorger |
| `raw` | `get_raw_lua` / `set_raw_lua`, der Notausgang für alles andere |
| `terrain` | Höhe, Wasser, Profil, Sichtlinie, Viewshed, Land-, Straßen- und Freiflächensuche, Export-Pipeline |
| `install` | Installationsbericht, Pfad setzen, Mod-Export-Hook, Autorenleitfaden, Diagnose-Mission |
| `report` | `validate`, `mission_report` |

### Erhaltungsschicht

pydcs modelliert nicht alles, was in einer .miz steht. Deshalb hebt `open_miz` die Original-Lua-Tabellen auf, und `save_miz` macht danach Folgendes:

- Es setzt fehlende Schlüssel aus dem Original wieder ein, zugeordnet über IDs. `preserved_count` und `preserved` im Ergebnis zeigen, was das war.
- Unveränderte Trigger-Regeln bekommen verlorene Felder wie `start_delay` zurück. Geänderte Regeln bleiben, wie sie sind.
- Zip-Einträge, die pydcs nicht schreibt (Kneeboards, Skripte, Bilder), werden übernommen.
- Es speichert atomar über eine temporäre Datei.

## 2. Einrichten und testen

```powershell
cd D:\DCSMCP; uv sync
```
```powershell
cd D:\DCSMCP; uv run python tests\test_tools.py
```
```powershell
cd D:\DCSMCP; uv run python tests\smoke_client.py
```
```powershell
cd D:\DCSMCP; uv run python tests\roundtrip.py
```
```powershell
cd D:\DCSMCP; uv run python tests\test_terrain.py
```

Testausgaben landen in `tests\out\`, das von git ignoriert wird.

`uv sync` schlägt fehl, solange Claude den Server ausführt, weil dann die EXE in der venv gesperrt ist. In dem Fall Claude beenden oder `uv run --no-sync …` nutzen.

Stand 05.12.2026:

- `test_tools`: 164/164.
- `smoke_client`: ok.
- `test_terrain`: 12/12.
- `roundtrip`: 0 verlorene Schlüssel bei 4 echten Missionen.
- Gegenprobe: Das kommerzielle dcs-mcp validiert die Testmission als `ok`.

### In Claude registrieren

Claude Code (nur dieses Projekt): `.mcp.json` ist bereits eingetragen. Global geht es so:

```powershell
claude mcp add dcs-local -- uv --directory D:\DCSMCP run dcs-mcp-local
```

Claude Desktop: in `%APPDATA%\Claude\claude_desktop_config.json` unter `mcpServers` steht seit 05.12.2026:

```json
"dcs-local": {
  "command": "D:\\DCSMCP\\.venv\\Scripts\\dcs-mcp-local.exe",
  "env": { "PYTHONWARNINGS": "ignore" }
}
```

Nach Codeänderungen Claude Desktop über das Tray-Icon **komplett beenden** und neu starten. Nach Änderungen an `pyproject.toml` vorher noch `uv sync` ausführen.

## 3. Geländedaten erzeugen (einmal pro Karte)

Ohne Export können die Gelände-Tools nur grob Land und Wasser unterscheiden (`global-land-mask`), Höhen fehlen dann. Echte Höhen und Oberflächentypen holst du dir so aus DCS selbst:

1. Mit `build_terrain_export_miz` (Karte, Mittelpunkt, `radius_km`) eine Export-Mission erzeugen lassen.
2. In `<DCS>\Scripts\MissionScripting.lua` vorübergehend die Zeilen `sanitizeModule('io')` und `sanitizeModule('lfs')` mit `--` auskommentieren.
3. Die Mission in DCS starten und warten, bis die Meldung „Gelände-Export fertig“ erscheint. Die Daten landen in `Saved Games\DCS\dcs-mcp-local\terrain-export`.
4. **Die beiden Zeilen in `MissionScripting.lua` sofort wieder aktivieren.** Solange sie auskommentiert sind, darf jede Mission, auch eine heruntergeladene, Dateien schreiben und lesen. Ein DCS-Update stellt die Datei ebenfalls wieder her.
5. Mit `import_terrain_export` die Daten in Kacheln umwandeln. Sie liegen dann in `%LOCALAPPDATA%\dcs-mcp-local\terrain`. `list_terrain_tiles` zeigt, was vorhanden ist.

`check_los` und `viewshed` rechnen mit nacktem Gelände und Erdkrümmung (4/3-Radius). Gebäude und Bäume berücksichtigen sie nicht, `scenery_obstruction` meldet deshalb „nicht verfügbar“.

## 4. Mod-Flugzeuge

`install_mod_export` legt den Hook `Saved Games\DCS\Scripts\Hooks\dcs-mcp-local-mod-export.lua` an. Er schreibt beim nächsten DCS-Start die Mod-Liste und Mod-Typen nach `Saved Games\DCS\dcs-mcp-local\mod-export.json` und löscht sich danach selbst. `register_mod_types` meldet sie danach als platzierbare Typen an, allerdings ohne Pylon- und Funkdaten. Entfernen kannst du den Hook mit `remove_mod_export`. Der Hook ist noch nicht in DCS getestet.

## 5. Bekannte Grenzen

- **Gelände** gibt es erst nach dem Export (Abschnitt 3).
- **Lagerbestand**: `set_warehouse_inventory` ändert nur Einträge, die schon einen `wsType` haben. Neue Waffen fügt man im ME hinzu oder über `set_raw_lua`.
- **Koalitionen**: Eine neue pydcs-Mission verteilt die Länder anders als der aktuelle Mission Editor. Mit `set_country_coalition` lässt sich das anpassen.
- **Datenstand**: Der hängt an der pydcs-Version. Neue Module fehlen eventuell bis zum nächsten Release (`uv lock --upgrade-package pydcs`).
- **Korrekturen durch den ME**: Der Server repariert nicht alles, was der Mission Editor beim Speichern korrigiert. Fertige Missionen einmal im ME öffnen und prüfen.
- **Kein Live-Zugriff**: Der Server bearbeitet nur Dateien und hat keine Verbindung zum laufenden Sim, genau wie das Original.
- **Sicherung**: Vor dem Bearbeiten wichtiger Missionen eine Kopie anlegen. Die Erhaltungsschicht ist an echten Missionen getestet, aber nicht an jeder denkbaren.
