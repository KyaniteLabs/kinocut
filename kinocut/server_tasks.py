"""MCP 2.x async task lifecycle middleware for long-running tool calls."""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from mcp.server.elicitation import elicit_with_validation
from mcp.server.mcpserver import Context
from mcp.shared.exceptions import MCPError
from mcp.shared.jsonrpc_dispatcher import progress_token_from_params
from mcp.types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    CallToolResult,
    CancelTaskResult,
    CreateTaskResult,
    GetTaskResult,
    ListTasksResult,
    Task,
    TaskStatus,
)

from .defaults import DEFAULT_POLL_INTERVAL_MS, DEFAULT_TTL_MS
from .limits import MAX_ACTIVE_TASKS, MAX_STORED_TASKS, MAX_TTL_MS, MIN_TTL_MS
from .process_tree import cancellation_scope

logger = logging.getLogger(__name__)

RELATED_TASK_META_KEY = "io.modelcontextprotocol/related-task"
_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clamp_ttl_ms(raw_ttl: Any) -> int:
    if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, (int, float)) or not math.isfinite(raw_ttl):
        return DEFAULT_TTL_MS
    return max(MIN_TTL_MS, min(MAX_TTL_MS, int(raw_ttl)))


def _require_task_id(params: Any) -> str:
    task_id = params.get("taskId") if isinstance(params, dict) else None
    if not isinstance(task_id, str) or not task_id.strip():
        raise MCPError(INVALID_PARAMS, "taskId is required")
    return task_id


def _format_task_result(
    raw: CallToolResult,
    task_id: str,
    result_formatter: Callable[[str], str | None] | None,
) -> dict[str, Any]:
    dumped = raw.model_dump(by_alias=True, exclude_none=True)
    if dumped.get("structuredContent") is not None and result_formatter is not None:
        content = dumped.get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            first = content[0]
            if first.get("type") == "text" and isinstance(first.get("text"), str):
                text = result_formatter(first["text"])
                if text is not None and text != first["text"]:
                    dumped = {**dumped, "content": [{**first, "text": text}, *content[1:]]}
    meta = dict(dumped.get("_meta") or {})
    meta[RELATED_TASK_META_KEY] = {"taskId": task_id}
    dumped["_meta"] = meta
    return dumped


@dataclass
class _TaskRecord:
    task_id: str
    status: TaskStatus
    created_at: str
    last_updated_at: str
    ttl_ms: int
    expires_monotonic: float
    session_key: str = "default"
    cancel_event: threading.Event = field(default_factory=threading.Event)
    status_message: str | None = None
    asyncio_task: asyncio.Task[None] | None = None
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    result_payload: dict[str, Any] | None = None
    error_code: int | None = None
    error_message: str | None = None

    def to_task(self) -> Task:
        return Task(
            task_id=self.task_id,
            status=self.status,
            status_message=self.status_message,
            created_at=self.created_at,
            last_updated_at=self.last_updated_at,
            ttl=self.ttl_ms,
            poll_interval=DEFAULT_POLL_INTERVAL_MS,
        )


class _TaskStore:
    """In-memory bounded registry for MCP 2.x background tool tasks."""

    def __init__(self) -> None:
        self._records: dict[str, _TaskRecord] = {}
        self._session_ids: weakref.WeakKeyDictionary[Any, str] = weakref.WeakKeyDictionary()

    def session_key_for(self, session: Any, request: Any = None) -> str:
        headers = getattr(request, "headers", None)
        header_sid = headers.get("mcp-session-id") if headers is not None and hasattr(headers, "get") else None
        if isinstance(header_sid, str) and header_sid.strip():
            return f"http:{header_sid.strip()}"
        if session is None:
            raise RuntimeError("Cannot isolate MCP task session: missing session header and connection anchor")
        anchor = getattr(session, "_connection", None)
        if anchor is None:
            raise RuntimeError("Cannot isolate MCP task session: missing session header and connection anchor")
        conn_sid = getattr(anchor, "session_id", None)
        if isinstance(conn_sid, str) and conn_sid.strip():
            return f"conn:{conn_sid.strip()}"
        try:
            key = self._session_ids.get(anchor)
            if key is None:
                key = uuid.uuid4().hex
                self._session_ids[anchor] = key
            return key
        except TypeError as exc:
            raise RuntimeError("Cannot isolate MCP task session: connection anchor is not weak-referenceable") from exc

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [
            tid
            for tid, rec in self._records.items()
            if rec.status in _TERMINAL_STATUSES and now >= rec.expires_monotonic
        ]
        for tid in expired:
            self._records.pop(tid, None)
        if len(self._records) <= MAX_STORED_TASKS:
            return
        terminal = sorted(
            (rec for rec in self._records.values() if rec.status in _TERMINAL_STATUSES),
            key=lambda rec: rec.expires_monotonic,
        )
        for rec in terminal[: max(0, len(self._records) - MAX_STORED_TASKS)]:
            self._records.pop(rec.task_id, None)

    def _active_count(self) -> int:
        return sum(1 for rec in self._records.values() if rec.status not in _TERMINAL_STATUSES)

    def _get_record(self, task_id: str, session_key: str = "default") -> _TaskRecord:
        self._prune_expired()
        record = self._records.get(task_id)
        if record is None or record.session_key != session_key:
            raise MCPError(INVALID_PARAMS, "Unknown task")
        return record

    def start_tool_task(
        self,
        server: Any,
        name: str,
        arguments: dict[str, Any],
        ttl_ms: Any,
        result_formatter: Callable[[str], str | None] | None = None,
        *,
        context: Any = None,
        session_key: str = "default",
    ) -> Task:
        self._prune_expired()
        if self._active_count() >= MAX_ACTIVE_TASKS:
            raise MCPError(INTERNAL_ERROR, "Too many active background tasks")
        clamped_ttl = _clamp_ttl_ms(ttl_ms)
        now_iso = _utc_now_iso()
        task_id = uuid.uuid4().hex
        record = _TaskRecord(
            task_id=task_id,
            status="working",
            created_at=now_iso,
            last_updated_at=now_iso,
            ttl_ms=clamped_ttl,
            expires_monotonic=time.monotonic() + clamped_ttl / 1000.0,
            session_key=session_key,
        )
        self._records[task_id] = record
        record.asyncio_task = asyncio.create_task(
            self._run_record(record, server, name, arguments, context, result_formatter)
        )
        return record.to_task()

    async def _run_record(
        self,
        record: _TaskRecord,
        server: Any,
        name: str,
        arguments: dict[str, Any],
        context: Any,
        result_formatter: Callable[[str], str | None] | None,
    ) -> None:
        try:
            with cancellation_scope(record.cancel_event):
                raw = await server.call_tool(name, arguments, context=context)
            if record.status != "cancelled":
                record.result_payload = _format_task_result(raw, record.task_id, result_formatter)
                record.status = "completed"
        except asyncio.CancelledError:
            record.status = "cancelled"
        except Exception:
            logger.exception("MCP background task %s failed unexpectedly", record.task_id)
            if record.status != "cancelled":
                record.status = "failed"
                record.error_code = INTERNAL_ERROR
                record.error_message = "Background tool execution failed"
        finally:
            record.last_updated_at = _utc_now_iso()
            record.expires_monotonic = time.monotonic() + record.ttl_ms / 1000.0
            record.done_event.set()

    def get_task(self, task_id: str, *, session_key: str = "default") -> GetTaskResult:
        return GetTaskResult(**self._get_record(task_id, session_key).to_task().model_dump())

    def list_tasks(self, *, session_key: str = "default") -> ListTasksResult:
        self._prune_expired()
        return ListTasksResult(
            tasks=[rec.to_task() for rec in self._records.values() if rec.session_key == session_key]
        )

    def cancel_task(self, task_id: str, *, session_key: str = "default") -> CancelTaskResult:
        record = self._get_record(task_id, session_key)
        if record.status in _TERMINAL_STATUSES:
            raise MCPError(INVALID_PARAMS, "Task is already terminal")
        record.status = "cancelled"
        record.last_updated_at = _utc_now_iso()
        record.expires_monotonic = time.monotonic() + record.ttl_ms / 1000.0
        record.cancel_event.set()
        if record.asyncio_task is not None and not record.asyncio_task.done():
            record.asyncio_task.cancel()
        record.done_event.set()
        return CancelTaskResult(**record.to_task().model_dump())

    async def await_result(self, task_id: str, *, session_key: str = "default") -> dict[str, Any]:
        record = self._get_record(task_id, session_key)
        await record.done_event.wait()
        if record.status == "cancelled":
            raise MCPError(INVALID_PARAMS, "Task was cancelled")
        if record.error_code is not None:
            raise MCPError(record.error_code, record.error_message or "Background tool execution failed")
        if record.result_payload is None:
            raise MCPError(INTERNAL_ERROR, "Background task produced no result")
        return record.result_payload

    def reset(self) -> None:
        for record in self._records.values():
            record.cancel_event.set()
            if record.asyncio_task is not None and not record.asyncio_task.done():
                record.asyncio_task.cancel()
        self._records.clear()
        self._session_ids.clear()


class _BackgroundTaskContext(Context[Any, Any]):
    """MCP Context using the standalone connection channel after tools/call returns CreateTaskResult."""

    def __init__(
        self,
        *,
        request_context: Any = None,
        mcp_server: Any = None,
        input_params: Any = None,
        subscriptions: Any = None,
        progress_token: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            request_context=request_context,
            mcp_server=mcp_server,
            input_params=input_params,
            subscriptions=subscriptions,
            **kwargs,
        )
        self._progress_token = progress_token

    async def elicit(self, message: str, schema: Any) -> Any:
        return await elicit_with_validation(
            session=self.request_context.session,
            message=message,
            schema=schema,
            related_request_id=None,
        )

    async def report_progress(
        self,
        progress: float,
        total: float | None = None,
        message: str | None = None,
    ) -> None:
        if self._progress_token is None:
            return
        await self.request_context.session.send_progress_notification(
            progress_token=self._progress_token,
            progress=progress,
            total=total,
            message=message,
            related_request_id=None,
        )


class _TaskMiddleware:
    """Serve MCP 2.x ``tasks/*`` requests and task-augmented ``tools/call``."""

    def __init__(
        self,
        server: Any,
        store: _TaskStore,
        result_formatter: Callable[[str], str | None] | None = None,
    ) -> None:
        self._server = server
        self._store = store
        self._result_formatter = result_formatter

    async def _start_task(self, ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        params = ctx.params
        name = params.get("name")
        arguments = params.get("arguments")
        task_spec = params.get("task")
        if not isinstance(name, str) or not name.strip() or not isinstance(task_spec, dict):
            raise MCPError(INVALID_PARAMS, "Invalid task-augmented tool call parameters")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise MCPError(INVALID_PARAMS, "Tool arguments must be an object")
        tool_manager = getattr(self._server, "_tool_manager", None)
        if tool_manager is not None and tool_manager.get_tool(name) is None:
            return await call_next(ctx)
        session = getattr(ctx, "session", None)
        session_key = self._store.session_key_for(session, getattr(ctx, "request", None))
        progress_token = progress_token_from_params(params)
        task_context = (
            _BackgroundTaskContext(
                request_context=ctx,
                mcp_server=self._server,
                subscriptions=getattr(self._server, "_subscriptions", None),
                progress_token=progress_token,
            )
            if session is not None
            else None
        )
        task = self._store.start_tool_task(
            self._server,
            name,
            arguments,
            task_spec.get("ttl"),
            result_formatter=self._result_formatter,
            context=task_context,
            session_key=session_key,
        )
        return CreateTaskResult(task=task).model_dump(by_alias=True, exclude_none=True)

    async def __call__(self, ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        method = ctx.method
        if method == "initialize":
            result = await call_next(ctx)
            if isinstance(result, dict):
                capabilities = dict(result.get("capabilities") or {})
                capabilities["tasks"] = {"list": {}, "cancel": {}, "requests": {"tools": {"call": {}}}}
                return {**result, "capabilities": capabilities}
            return result
        if method == "tools/call" and isinstance(ctx.params, dict) and ctx.params.get("task") is not None:
            return await self._start_task(ctx, call_next)
        if method not in {"tasks/get", "tasks/list", "tasks/cancel", "tasks/result"}:
            return await call_next(ctx)
        session_key = self._store.session_key_for(getattr(ctx, "session", None), getattr(ctx, "request", None))
        if method == "tasks/get":
            return self._store.get_task(_require_task_id(ctx.params), session_key=session_key).model_dump(
                by_alias=True, exclude_none=True
            )
        if method == "tasks/list":
            return self._store.list_tasks(session_key=session_key).model_dump(by_alias=True, exclude_none=True)
        if method == "tasks/cancel":
            return self._store.cancel_task(_require_task_id(ctx.params), session_key=session_key).model_dump(
                by_alias=True, exclude_none=True
            )
        return await self._store.await_result(_require_task_id(ctx.params), session_key=session_key)
