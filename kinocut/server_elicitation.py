"""Client-capability-gated MCP 2.x form elicitation helpers."""

from __future__ import annotations

from typing import Any, Literal

from mcp.types import ClientCapabilities, ElicitationCapability
from pydantic import BaseModel, Field

ApprovalDecision = Literal["accepted", "declined", "cancelled", "unsupported"]


class _ApprovalForm(BaseModel):
    """Minimal boolean confirmation form for MCP form elicitation."""

    approve: bool = Field(description="Confirm proceeding with this operation")


def client_supports_elicitation(ctx: Any) -> bool:
    """Return True only when ``ctx`` can elicit and the client advertised elicitation."""
    if ctx is None or not callable(getattr(ctx, "elicit", None)):
        return False
    caps = getattr(ctx, "client_capabilities", None)
    if caps is not None:
        return getattr(caps, "elicitation", None) is not None
    session = getattr(ctx, "session", None)
    check = getattr(session, "check_client_capability", None)
    if not callable(check):
        return False
    try:
        return bool(check(ClientCapabilities(elicitation=ElicitationCapability())))
    except Exception:
        return False


async def request_approval(ctx: Any, message: str) -> ApprovalDecision:
    """Prompt an elicitation-capable client for confirmation; fail closed on errors."""
    if not client_supports_elicitation(ctx):
        return "unsupported"
    try:
        result = await ctx.elicit(message, _ApprovalForm)
    except Exception:
        return "cancelled"
    action = getattr(result, "action", None)
    if action == "accept":
        data = getattr(result, "data", None)
        return "accepted" if bool(getattr(data, "approve", False)) else "declined"
    if action == "decline":
        return "declined"
    return "cancelled"
