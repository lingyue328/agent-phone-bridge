import json
import sys
import tempfile
import unittest
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class StdioTest(unittest.IsolatedAsyncioTestCase):
    async def test_stage_cancel_and_status_over_real_mcp(self):
        with tempfile.TemporaryDirectory() as state:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-c", "from agent_phone_bridge.mcp_server import main; main()"],
                env={"PHONE_BRIDGE_STATE": state},
            )
            async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
                await client.initialize()
                tools = await client.list_tools()
                self.assertEqual(
                    {tool.name for tool in tools.tools}, {"phone_prepare", "phone_status", "phone_cancel"}
                )
                request_id = str(uuid.uuid4())
                envelope = {"request_id": request_id}
                result = await client.call_tool(
                    "phone_prepare",
                    {**envelope, "destination": "+12025550123", "purpose": "A synthetic call"},
                )
                self.assertFalse(result.isError)
                self.assertEqual(json.loads(result.content[0].text)["state"], "pending")
                await client.call_tool("phone_cancel", envelope)
                result = await client.call_tool("phone_status", envelope)
                self.assertEqual(json.loads(result.content[0].text)["state"], "cancelled")
