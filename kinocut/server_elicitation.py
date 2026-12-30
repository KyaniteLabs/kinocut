"""Client-capability-gated MCP 2.x form elicitation helpers."""

from __future__ import annotations

import logging
from typing import Any, Literal

from mcp.shared.exceptions import MCPError
from mcp.types import ClientCapabilities, ElicitationCapability
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

ApprovalDecision = Literal["accepted", "declined", "cancelled", "unsupported"]


class _ApprovalForm(BaseModel):
    """Minimal boolean confirmation form for MCP form elicitation."""

    approve: bool = Field(description="Confirm proceeding with this operation")


def client_supports_elicitation(ctx: Any) -> bool:
    """Return True only when ``ctx`` can elicit and the client advertised elicitation."""
    if ctx is None or not callable(getattr(ctx, "elicit", None)):
        return False
    try:
        session = ctx.session
    except (AttributeError, ValueError):
        return False
    if session is None:
        return False
    try:
        return bool(session.check_client_capability(ClientCapabilities(elicitation=ElicitationCapability())))
    except (AttributeError, TypeError, ValueError):
        return False


async def request_approval(ctx: Any, message: str) -> ApprovalDecision:
    """Prompt an elicitation-capable client for confirmation; fail closed on errors."""
    if not client_supports_elicitation(ctx):
        return "unsupported"
    try:
        result = await ctx.elicit(message, _ApprovalForm)
    except MCPError:
        return "unsupported"
    except Exception:
        logger.warning("MCP elicitation failed unexpectedly; treating as unsupported", exc_info=True)
        return "unsupported"
    action = getattr(result, "action", None)
    if action == "accept":
        data = getattr(result, "data", None)
        return "accepted" if bool(getattr(data, "approve", False)) else "declined"
    if action == "decline":
        return "declined"
    return "cancelled"
