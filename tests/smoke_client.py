"""Startet den Server über stdio (wie Claude es tut) und ruft einige Tools über das MCP-Protokoll auf."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

OUT = Path(__file__).resolve().parent / "out" / "smoke_test.miz"


async def call(s: ClientSession, tool: str, **args):
    r = await s.call_tool(tool, args)
    text = "".join(c.text for c in r.content if hasattr(c, "text")) if r.content else ""
    print(f"-- {tool}: {'FEHLER ' if r.is_error else ''}{text[:200]}")
    if r.is_error:
        sys.exit(1)
    if r.structured_content is not None:
        sc = r.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    return json.loads(text) if text.strip()[:1] in "[{" else text


async def main():
    params = StdioServerParameters(command=sys.executable, args=["-m", "dcs_mcp_local"],
                                   env={"PYTHONWARNINGS": "ignore"})
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = await s.list_tools()
        print(f"{len(tools.tools)} Tools")
        mid = (await call(s, "new_miz", terrain="Caucasus"))["mission_id"]
        await call(s, "create_cap_flight_v2", mission_id=mid, country_name="USA", aircraft_type="FA-18C_hornet",
                   patrol_start={"lat": 42.3, "lon": 42.2}, patrol_end={"lat": 42.5, "lon": 42.0},
                   start="cold", airfield="Batumi", client=True, group_name="Enfield")
        await call(s, "create_sa11_site", mission_id=mid, country_name="Russia",
                   position={"lat": 42.6, "lon": 42.9}, heading_deg=240)
        await call(s, "add_trigger", mission_id=mid, comment="Start", kind="mission_start",
                   actions=[{"type": "MessageToAll", "text": "Viel Erfolg", "seconds": 10}])
        await call(s, "set_briefing", mission_id=mid, description="Smoke-Test über stdio")
        rep = await call(s, "mission_report", mission_id=mid)
        print("   verdict:", rep["verdict"], "warnings:", len(rep["warnings"]))
        OUT.parent.mkdir(exist_ok=True)
        await call(s, "save_miz", mission_id=mid, path=str(OUT))
        mid2 = (await call(s, "open_miz", path=str(OUT)))["mission_id"]
        groups = await call(s, "list_groups", mission_id=mid2)
        print("   Gruppen nach Neuladen:", [g["name"] for g in groups])
        sessions = await call(s, "list_sessions")
        print("   Sessions:", len(sessions))


asyncio.run(main())
