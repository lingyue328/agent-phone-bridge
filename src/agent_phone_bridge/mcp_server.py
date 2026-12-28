"""Local MCP staging and receipts."""

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .queue import local_queue

server = FastMCP(
    "Agent Phone Bridge",
    instructions=(
        "Use phone_prepare for a call the user requested, with a stable UUID, an E.164 destination "
        "and a concrete purpose. Give the user the request ID. A pending request needs local "
        "operator approval. Read the same ID with phone_status and report only observed outcomes. "
        "A simulated receipt means no real phone call took place. phone_cancel only clears a pending request."
    ),
)


@server.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
    )
)
def phone_prepare(request_id: str, destination: str, purpose: str) -> dict:
    """Stage one explicitly requested outbound call using a stable UUID and an E.164 number.

    The operator must review and approve the request in a separate terminal before it dials.
    A pending request does not mean the call was placed.
    """
    return local_queue().prepare(request_id, destination, purpose)


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
def phone_status(request_id: str) -> dict:
    """Read the numeric timing and outcome of an existing phone request."""
    return local_queue().status(request_id)


@server.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
    )
)
def phone_cancel(request_id: str) -> dict:
    """Discard a pending request. This does not hang up an active phone call."""
    return local_queue().cancel(request_id)


def main():
    server.run(transport="stdio")
