import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent_phone_bridge.control import Simulator, dispatch
from agent_phone_bridge.queue import Queue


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

    async def test_bundle_connects_to_the_operator_queue(self):
        root = Path(__file__).resolve().parents[1] / "plugin"
        manifest = json.loads((root / "mcp.json").read_text(encoding="utf-8"))
        definition = manifest["mcpServers"]["phone"]
        self.assertEqual(definition["type"], "stdio")
        with tempfile.TemporaryDirectory(prefix="phone plugin ") as folder:
            directory = Path(folder)
            state = directory / "state"
            data = directory / "data"
            bin_dir = data / "agent-phone-bridge" / "venv" / "bin"
            bin_dir.mkdir(parents=True)
            executable = Path(sys.executable).with_name("agent-phone-mcp")
            self.assertTrue(executable.is_file(), "Install the project before testing the bundle.")
            (bin_dir / "agent-phone-mcp").symlink_to(executable)
            params = StdioServerParameters(
                command=str(root / definition["command"]),
                env={"XDG_DATA_HOME": str(data), "PHONE_BRIDGE_STATE": str(state)},
            )
            async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
                initialized = await client.initialize()
                self.assertIn("local operator approval", initialized.instructions)
                request_id = str(uuid.uuid4())
                request = {"request_id": request_id}
                created = await client.call_tool(
                    "phone_prepare",
                    {**request, "destination": "+12025550123", "purpose": "Check the simulated plugin"},
                )
                self.assertFalse(created.isError)
                self.assertEqual(json.loads(created.content[0].text)["state"], "pending")
                await dispatch(Queue(state), request_id, Simulator())
                status = await client.call_tool("phone_status", request)
                result = json.loads(status.content[0].text)
                self.assertEqual(result["id"], request_id)
                self.assertEqual((result["state"], result["result"]), ("finished", "simulated"))
                self.assertNotIn("destination", result)
