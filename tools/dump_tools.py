"""Writes server/tools.json (the tool list the launcher shows while it is still installing).
Run after changing tools in server/main.py:  <venv python> tools/dump_tools.py <venv python>"""
import asyncio, os, sys, json
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
async def main():
    p = StdioServerParameters(command=sys.argv[1], args=[os.path.join(ROOT, "server", "main.py")])
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            data = [t.model_dump(mode="json", exclude_none=True, by_alias=True) for t in tools.tools]
            with open(os.path.join(ROOT, "server", "tools.json"), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            print(len(data), "tools written")
asyncio.run(main())
