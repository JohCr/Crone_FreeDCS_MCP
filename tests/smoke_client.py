"""Startet den eigenen Server über stdio (wie Claude es tut) und ruft ein paar Tools auf."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

OUT = Path(__file__).resolve().parent / "out" / "smoke_test.miz"


async def call(s: ClientSession, tool: str, **args):
    r = await s.call_tool(tool, args)
    text = r.content[0].text if r.content else ""
    print(f"-- {tool}: {'FEHLER ' if r.is_error else ''}{text[:300]}")
    if r.is_error:
        sys.exit(1)
    return json.loads(text) if text.strip()[:1] in "[{" else text


async def main():
    params = StdioServerParameters(command=sys.executable, args=["-m", "dcs_mcp_local"])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = await s.list_tools()
        print("Tools:", [t.name for t in tools.tools])
        await call(s, "list_theaters")
        mid = (await call(s, "new_miz", terrain="Caucasus"))["mission_id"]
        await call(s, "add_flight", mission_id=mid, country="USA", name="Enfield 1",
                   aircraft_type="FA-18C_hornet", main_task="CAP", airfield="Batumi", client=True)
        await call(s, "add_flight", mission_id=mid, country="Russia", name="Bandit 1",
                   aircraft_type="MiG-29S", main_task="CAP", lat=42.8, lon=42.2)
        await call(s, "add_vehicle_group", mission_id=mid, country="Russia", name="Armor 1",
                   unit_type="T-72B", lat=42.25, lon=42.7, group_size=4)
        await call(s, "add_waypoint", mission_id=mid, group_name="Enfield 1", lat=42.6, lon=42.1)
        await call(s, "set_briefing", mission_id=mid, description="Smoke-Test")
        await call(s, "summarize_mission", mission_id=mid)
        OUT.parent.mkdir(exist_ok=True)
        await call(s, "save_miz", mission_id=mid, path=str(OUT))
        mid2 = (await call(s, "open_miz", path=str(OUT)))["mission_id"]
        await call(s, "list_groups", mission_id=mid2, coalition="red")
        await call(s, "bearing_distance", lat1=41.61, lon1=41.6, lat2=42.25, lon2=42.7)
        await call(s, "list_sessions")


asyncio.run(main())
