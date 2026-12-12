"""Rich output formatting helpers for Hyperframes CLI commands."""

from __future__ import annotations

from typing import Any

from rich.markup import escape
from rich.panel import Panel
from rich.table import Table


def _model_dump(result: Any) -> Any:
    return result.model_dump() if hasattr(result, "model_dump") else result


def _console() -> Any:
    from . import formatting

    return formatting.console


def _success_panel(content: str | list[str], title: str = "Done", border_style: str = "green") -> None:
    from . import formatting

    formatting._format_success_panel(content, title=title, border_style=border_style)


def _format_hyperframes_render(result: Any, project_path: str) -> None:
    data = _model_dump(result)
    lines = [
        f"[bold green]Project:[/bold green] {project_path}",
        f"[bold green]Output:[/bold green] {data.get('output_path', 'N/A')}",
    ]
    if data.get("resolution"):
        lines.append(f"[bold green]Resolution:[/bold green] {data['resolution']}")
    if data.get("codec"):
        lines.append(f"[bold green]Codec:[/bold green] {data['codec']}")
    if data.get("size_mb") is not None:
        lines.append(f"[bold green]Size:[/bold green] {data['size_mb']:.2f} MB")
    if data.get("render_time") is not None:
        lines.append(f"[bold green]Render time:[/bold green] {data['render_time']:.1f}s")
    _success_panel(lines, title="Hyperframes Render")


def _format_hyperframes_compositions(result: Any, project_path: str) -> None:
    data = _model_dump(result)
    table = Table(title=f"Compositions — {project_path}")
    table.add_column("ID", style="bold cyan")
    table.add_column("Width")
    table.add_column("Height")
    table.add_column("FPS")
    table.add_column("Frames")
    for comp in data.get("compositions", []):
        table.add_row(
            comp.get("id", ""),
            str(comp.get("width", "")),
            str(comp.get("height", "")),
            str(comp.get("fps", "")),
            str(comp.get("duration_in_frames", "")),
        )
    _console().print(table)


def _format_hyperframes_preview(result: Any) -> None:
    data = _model_dump(result) if hasattr(result, "model_dump") else (result if isinstance(result, dict) else {})
    _success_panel(
        f"[bold green]Preview running:[/bold green] {data.get('url', 'N/A')}\n"
        f"[bold green]Port:[/bold green] {data.get('port', 'N/A')}\n"
        f"[bold green]Project:[/bold green] {data.get('project_path', 'N/A')}",
        title="Hyperframes Preview",
    )


def _format_hyperframes_still(result: Any, project_path: str) -> None:
    data = _model_dump(result)
    lines = [
        f"[bold green]Project:[/bold green] {project_path}",
        f"[bold green]Frame:[/bold green] {data.get('frame', 0)}",
        f"[bold green]Output:[/bold green] {data.get('output_path', 'N/A')}",
    ]
    if data.get("resolution"):
        lines.append(f"[bold green]Resolution:[/bold green] {data['resolution']}")
    _success_panel(lines, title="Hyperframes Still")


def _format_hyperframes_init(result: Any) -> None:
    data = _model_dump(result)
    lines = [
        f"[bold green]Project:[/bold green] {data.get('project_path', 'N/A')}",
        f"[bold green]Template:[/bold green] {data.get('template', 'N/A')}",
    ]
    if data.get("files"):
        lines.append(f"[bold green]Files created:[/bold green] {len(data['files'])}")
    _success_panel(lines, title="Hyperframes Project Created")


def _format_hyperframes_add_block(result: Any) -> None:
    data = _model_dump(result)
    lines = [
        f"[bold green]Project:[/bold green] {data.get('project_path', 'N/A')}",
        f"[bold green]Block:[/bold green] {data.get('block_name', 'N/A')}",
    ]
    if data.get("files_added"):
        lines.append(f"[bold green]Files added:[/bold green] {len(data['files_added'])}")
    _success_panel(lines, title="Hyperframes Block Added")


def _format_hyperframes_validate(result: Any) -> None:
    data = _model_dump(result)
    status = "[green]Valid[/green]" if data.get("valid") else "[red]Invalid[/red]"
    lines = [
        f"[bold green]Project:[/bold green] {data.get('project_path', 'N/A')}",
        f"[bold green]Status:[/bold green] {status}",
    ]
    if data.get("issues"):
        lines.append(f"[red]Issues ({len(data['issues'])}):[/red]")
        for issue in data["issues"]:
            lines.append(f"  - {issue}")
    if data.get("warnings"):
        lines.append(f"[yellow]Warnings ({len(data['warnings'])}):[/yellow]")
        for warning in data["warnings"]:
            lines.append(f"  - {warning}")
    _console().print(
        Panel(
            "\n".join(lines),
            border_style="green" if data.get("valid") else "red",
            title="Hyperframes Validate",
        )
    )


def _format_hyperframes_doctor(result: Any) -> None:
    dump = _model_dump(result)
    data = dump.get("data") if isinstance(dump, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        _console().print(escape(str(dump.get("stdout") if isinstance(dump, dict) else dump) or "No doctor output"))
        return
    from ..hyperframes_ops_helpers import _doctor_check_is_optional

    ok = bool(dump.get("success", data.get("required_ok", data.get("ok"))))
    lines = []
    for check in data["checks"]:
        if not isinstance(check, dict):
            continue
        optional = _doctor_check_is_optional(check)
        if check.get("ok"):
            mark = "[green]✓[/green]"
        elif optional:
            mark = "[yellow]-[/yellow]"
        else:
            mark = "[red]✗[/red]"
        name = escape(str(check.get("name", "?")))
        detail = escape(str(check.get("detail", "")))
        suffix = " [dim](optional)[/dim]" if optional and not check.get("ok") else ""
        lines.append(f"{mark} [bold]{name}[/bold]: {detail}{suffix}")
        if not check.get("ok") and check.get("hint"):
            lines.append(f"    [dim]hint:[/dim] {escape(str(check['hint']))}")
    failed_required = data.get("failed_required") or []
    failed_optional = data.get("failed_optional") or []
    if ok:
        verdict = "[green]Ready[/green] — all required checks passed"
    else:
        verdict = f"[red]Not ready[/red] — required checks failed: {escape(', '.join(failed_required))}"
    if failed_optional:
        verdict += f"\n[yellow]Optional features unavailable:[/yellow] {escape(', '.join(failed_optional))}"
    lines.extend(["", verdict])
    _console().print(Panel("\n".join(lines), border_style="green" if ok else "red", title="Hyperframes Doctor"))


def _format_hyperframes_pipeline(result: Any, project_path: str) -> None:
    data = _model_dump(result)
    lines = [
        f"[bold green]Project:[/bold green] {project_path}",
        f"[bold green]Hyperframes output:[/bold green] {data.get('hyperframes_output', 'N/A')}",
        f"[bold green]Final output:[/bold green] {data.get('final_output', 'N/A')}",
    ]
    if data.get("operations"):
        lines.append(f"[bold green]Post-process ops:[/bold green] {', '.join(data['operations'])}")
    _success_panel(lines, title="Hyperframes Pipeline")
