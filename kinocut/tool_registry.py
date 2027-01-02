"""Declarative MCP tool profiles and lazy registration.

The server owns one complete tool catalog, but only the selected profile is
registered with MCP.  Hidden tools remain searchable: discovery loads the
catalog on demand and restores the selected registration surface afterwards.

Default and profile modes additionally register the compact *family* surface
(``kinocut.tool_families``): typed dispatch tools that reach every registry
operation without advertising one schema per operation.  ``all`` mode is the
legacy full-catalog surface and stays exactly the registry — the family tools
are hidden there, where every operation is already directly registered.
"""

from __future__ import annotations

import copy
import importlib
import os
import sys
from collections.abc import Iterable, Mapping
from typing import Any


# Keep this table boring and reviewable.  The registration module is a
# deliberate boundary: adding a tool requires assigning it to a profile here,
# rather than editing a second set of conditional registration branches.
TOOL_NAMES_BY_MODULE: Mapping[str, tuple[str, ...]] = {
    "server_tools_advanced": (
        "video_filter",
        "video_luma_key",
        "video_shape_mask",
        "video_hls_segment",
        "video_reverse",
        "video_chroma_key",
        "video_normalize_audio",
        "video_overlay",
        "video_split_screen",
        "video_detect_scenes",
        "video_create_from_images",
        "video_export_frames",
        "video_generate_subtitles",
        "video_compare_quality",
        "video_read_metadata",
        "video_write_metadata",
        "video_stabilize",
        "video_apply_mask",
        "video_audio_waveform",
        "video_batch",
        "video_cleanup",
        "video_composite_layers",
    ),
    "server_tools_ai": (
        "video_ai_remove_silence",
        "video_ai_transcribe",
        "video_analyze",
        "video_ai_scene_detect",
        "video_ai_stem_separation",
        "video_ai_upscale",
        "video_ai_color_grade",
        "video_fix_design_issues",
    ),
    "server_tools_qc": (
        "video_quality_check",
        "video_release_checkpoint",
        "video_design_quality_check",
    ),
    "server_tools_aivideo": (
        "video_verdict",
        "video_acceptance_eval",
        "video_body_swap",
        "video_salvage",
    ),
    "server_tools_audio": (
        "video_mix_audio",
        "audio_synthesize",
        "audio_preset",
        "audio_sequence",
        "audio_compose",
        "audio_effects",
        "video_add_generated_audio",
        "video_audio_spatial",
        "video_duck_audio",
        "video_audio_bed",
    ),
    "server_tools_basic": (
        "video_info",
        "video_trim",
        "video_merge",
        "video_add_text",
        "video_add_texts",
        "video_add_audio",
        "video_resize",
        "video_convert",
        "video_speed",
        "search_tools",
    ),
    "server_tools_creation": (
        "video_project_create",
        "style_pack_read",
        "storyboard_read",
        "shot_prompt_render",
    ),
    "server_tools_doctor": ("video_doctor",),
    "server_tools_effects": (
        "effect_vignette",
        "effect_chromatic_aberration",
        "effect_scanlines",
        "effect_noise",
        "effect_glow",
        "video_layout_grid",
        "video_layout_pip",
        "video_text_animated",
        "video_subtitles_styled",
        "video_mograph_count",
        "video_mograph_progress",
        "video_info_detailed",
        "video_auto_chapters",
        "transition_glitch",
        "transition_pixelate",
        "transition_morph",
    ),
    "server_tools_glitch": (
        "glitch_rgb_shift",
        "glitch_scanline_jitter",
        "glitch_screen_tearing",
        "glitch_vhs_tracking",
        "glitch_macroblocking",
        "glitch_datamoshing",
        "glitch_cmyk_split",
        "glitch_turbulent_displacement",
    ),
    "server_tools_glitch_shader": (
        "glitch_digital_feedback",
        "glitch_slit_scan",
        "glitch_depth_splatting",
        "glitch_point_cloud",
    ),
    "server_tools_guardrails": (
        "video_validate_text_layout",
        "video_extract_frame",
    ),
    "server_tools_hyperframes": (
        "hyperframes_render",
        "hyperframes_compositions",
        "hyperframes_preview",
        "hyperframes_still",
        "hyperframes_snapshot",
        "hyperframes_inspect",
        "hyperframes_info",
        "hyperframes_catalog",
        "hyperframes_capture",
        "hyperframes_tts",
        "hyperframes_transcribe",
        "hyperframes_remove_background",
        "hyperframes_doctor",
        "hyperframes_benchmark",
        "hyperframes_init",
        "hyperframes_add_block",
        "hyperframes_validate",
        "hyperframes_to_mcpvideo",
    ),
    "server_tools_image": (
        "image_extract_colors",
        "image_generate_palette",
        "image_analyze_product",
        "still_match",
        "still_grade",
        "still_gate",
        "image_edit",
        "still_package",
    ),
    "server_tools_direct": ("video_direct", "video_direct_apply"),
    "server_tools_conversation": ("video_conversation", "video_conversation_capabilities"),
    "server_tools_inspection": (
        "video_ingest",
        "video_preflight",
        "video_inspect_temporal",
        "video_job_status",
    ),
    "server_tools_intent": (
        "video_find_moments",
        "video_project_recipe_export",
        "video_project_recipe_replay",
        "video_intent",
        "video_propose_broll",
        "video_translate_captions",
        "video_language_coverage",
        "video_review_run",
        "video_review_decide",
        "video_propose_mutations",
        "video_init_project",
        "video_brand_kit",
        "video_estimate_operation",
        "video_cutfile_validate",
        "video_cutfile_render",
        "video_metric_qc",
        "video_timeline_ir_validate",
        "video_qc_vision",
        "video_qc_narrative",
        "video_generative_plan",
        "video_otio_export",
        "video_otio_import",
        "video_review_ui",
        "video_dub_plan",
        "video_publish_validate",
        "video_hook_candidates",
        "video_audiogram_plan",
        "video_punch_zoom_plan",
        "video_seek_frame",
        "video_edit_session",
    ),
    "server_tools_media": (
        "video_thumbnail",
        "video_preview",
        "video_storyboard",
        "video_review_card",
        "video_subtitles",
        "video_watermark",
        "video_export",
        "video_crop",
        "video_rotate",
        "video_fade",
        "video_edit",
        "video_template_preview",
        "video_extract_audio",
    ),
    "server_tools_motion_acceptance": ("video_record_motion_acceptance",),
    "server_tools_postrescue": (
        "video_semantic_timeline",
        "video_semantic_query",
        "video_timeline_edit_plan",
        "video_visual_transform_plan",
        "video_restoration_plan",
        "video_composition_plan",
        "video_creative_autopilot_plan",
        "video_remote_egress_plan",
    ),
    "server_tools_release": (
        "video_review_package",
        "video_publish_gate",
        "video_review_decision",
        "video_learning_report",
        "video_cost_ledger",
        "video_recipe_capture",
        "video_capabilities",
        "video_benchmark_run",
    ),
    "server_tools_repurpose": ("video_repurpose_plan", "video_repurpose"),
    "server_tools_rescue": ("video_rescue_plan", "video_rescue_render", "video_rescue_inspect"),
    "server_tools_revideo": ("revideo_materialize", "revideo_install", "revideo_render", "revideo_render_job"),
    "server_tools_shorts": (
        "video_shorts",
        "shorts_plan_create",
        "shorts_plan_show",
        "shorts_review",
        "shorts_render",
        "shorts_package",
    ),
    "server_tools_sound": (
        "sound_capabilities",
        "sound_plan_validate",
        "sound_voice_batch",
        "sound_mix_render",
        "sound_master_render",
        "sound_qa_loudness",
        "sound_qa_asr",
    ),
    "server_tools_workflow": (
        "video_workflow_validate",
        "video_workflow_plan",
        "video_workflow_render",
        "video_workflow_inspect",
    ),
}

MODULE_PROFILE_TAGS: Mapping[str, tuple[str, ...]] = {
    "server_tools_advanced": ("editor", "advanced"),
    "server_tools_ai": ("ai",),
    "server_tools_qc": ("inspection", "ai"),
    "server_tools_aivideo": ("ai",),
    "server_tools_audio": ("editor", "audio"),
    "server_tools_basic": ("editor",),
    "server_tools_creation": ("editor", "creation"),
    "server_tools_doctor": ("inspection",),
    "server_tools_effects": ("editor", "effects"),
    "server_tools_glitch": ("editor", "effects"),
    "server_tools_glitch_shader": ("editor", "effects"),
    "server_tools_guardrails": ("editor", "guardrails"),
    "server_tools_hyperframes": ("hyperframes",),
    "server_tools_image": ("image",),
    "server_tools_direct": ("intent",),
    "server_tools_conversation": ("intent",),
    "server_tools_inspection": ("editor", "inspection"),
    "server_tools_intent": ("intent",),
    "server_tools_media": ("editor", "media"),
    "server_tools_motion_acceptance": ("editor", "inspection"),
    "server_tools_postrescue": ("postrescue",),
    "server_tools_release": ("release",),
    "server_tools_repurpose": ("editor", "repurpose"),
    "server_tools_rescue": ("rescue",),
    "server_tools_revideo": ("revideo",),
    "server_tools_shorts": ("editor", "shorts"),
    "server_tools_sound": ("audio",),
    "server_tools_workflow": ("editor", "workflow"),
}

# The default is the hot path only: the direct tools nearly every session
# calls, plus the compact family dispatchers (registered separately), which
# already reach every registry operation. Everything else stays one
# ``list_operations`` call away, or visible with ``KINOCUT_TOOLS=all``.
CORE_TOOLS = frozenset(
    {
        "video_info",
        "video_trim",
        "video_merge",
        "video_add_text",
        "video_add_audio",
        "video_extract_frame",
        "video_shorts",
        "video_doctor",
    }
)

TOOL_MODULE_BY_NAME = {name: module for module, names in TOOL_NAMES_BY_MODULE.items() for name in names}

# Public, inspectable table: tool name -> profile tags.  ``core`` is additive;
# ``all`` is an explicit mode and therefore does not need to be repeated on
# every row.
TOOL_REGISTRY: dict[str, tuple[str, ...]] = {
    name: tuple(sorted({*MODULE_PROFILE_TAGS[module], *(("core",) if name in CORE_TOOLS else ())}))
    for module, names in TOOL_NAMES_BY_MODULE.items()
    for name in names
}

if CORE_TOOLS - TOOL_MODULE_BY_NAME.keys():
    raise RuntimeError("MCP core tool table names an unregistered tool")


def _tool_manager() -> Any:
    from .server_app import mcp

    return mcp._tool_manager


def parse_tool_mode(raw: str | None = None) -> tuple[str, frozenset[str]]:
    """Resolve ``KINOCUT_TOOLS`` into a stable mode and profile set."""

    value = (raw if raw is not None else os.environ.get("KINOCUT_TOOLS", "")).strip().lower()
    if not value or value == "core":
        return "default", frozenset({"core"})
    if value == "all":
        return "all", frozenset()
    profiles = frozenset(part.removeprefix("profile:").strip() for part in value.split(",") if part.strip())
    known = {tag for tags in TOOL_REGISTRY.values() for tag in tags} - {"core"}
    unknown = profiles - known
    if (
        unknown
        or not profiles
        or any("profile:" not in part and part.strip() not in known for part in value.split(","))
    ):
        allowed = ", ".join(sorted(known))
        raise ValueError(f"KINOCUT_TOOLS must be all, core, or profile:<name> (available: {allowed})")
    return f"profile:{','.join(sorted(profiles))}", profiles | {"core"}


def _family_surface_tools() -> frozenset[str]:
    """Compact-surface tool names (lazy: ``tool_families`` imports this module)."""

    from .tool_families import FAMILY_SURFACE_TOOLS

    return FAMILY_SURFACE_TOOLS


def _allowed_names(mode: str, profiles: Iterable[str]) -> frozenset[str]:
    if mode == "all":
        # The legacy full-catalog surface: exactly the registry, byte for byte.
        return frozenset(TOOL_REGISTRY)
    selected = set(profiles)
    selected_names = frozenset(name for name, tags in TOOL_REGISTRY.items() if selected.intersection(tags))
    return selected_names | _family_surface_tools()


def _import_tool_module(module: str) -> Any:
    return importlib.import_module(f".{module}", __package__)


def _with_user_language(name: str, description: str) -> str:
    """Append the operation's user-language line to the description the catalog indexes.

    The line says what a person asks for, which the docstring does not, so
    retrieval can match ordinary wording. It is appended after the docstring,
    never in front of it, so every surface that shows only the first line
    (``list_operations``, ``search_tools``, the reference index) is unchanged.
    See ``kinocut.operation_aliases``.
    """

    from .operation_aliases import operation_alias

    line = operation_alias(name)
    if not line:
        return description
    return f"{description.rstrip()}\n\n{line}" if description.strip() else line


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


class ToolSurface:
    """The selected MCP surface: mode, profiles, catalog and hidden registrations.

    Importing a ``server_tools_*`` module registers every tool in it via
    ``@mcp.tool()``, and a second import is a no-op, so a registration that is
    not on the selected surface is stashed in ``hidden`` instead of deleted; a
    later ``select`` can restore it.  ``select`` is the only way to change the
    mode.  Every other method loads more modules and then re-applies the
    current selection, so the wire surface never widens as a side effect.
    """

    def __init__(self) -> None:
        self.mode = "default"
        self.profiles: frozenset[str] = frozenset({"core"})
        self.catalog: dict[str, dict[str, Any]] = {}
        self.hidden: dict[str, Any] = {}
        self._full_descriptions: dict[str, str | None] = {}
        self._full_parameters: dict[str, dict[str, Any]] = {}
        self._loaded_modules: set[str] = set()
        self._sync_signature: tuple[Any, ...] | None = None
        self._tool_render_state: dict[str, tuple[bool, bool]] = {}

    def _current_sync_signature(self) -> tuple[Any, ...]:
        return (
            self.mode,
            self.profiles,
            _truthy_env("KINOCUT_VERBOSE_TOOL_DOCS"),
            _truthy_env("KINOCUT_COMPACT_SCHEMAS"),
            len(_tool_manager()._tools),
            len(self.hidden),
        )

    def select(self, raw: str | None = None) -> None:
        """Load and expose the surface ``KINOCUT_TOOLS`` (or ``raw``) names."""

        self.mode, self.profiles = parse_tool_mode(raw)
        allowed = _allowed_names(self.mode, self.profiles)
        try:
            for module, names in TOOL_NAMES_BY_MODULE.items():
                if not allowed.isdisjoint(names):
                    _import_tool_module(module)
                    self._loaded_modules.add(module)
            if self.mode != "all":
                # Default and profile modes carry the compact family dispatchers;
                # the legacy ``all`` surface stays exactly the registry.
                _import_tool_module("server_tools_families")
                self._loaded_modules.add("server_tools_families")
        finally:
            self._sync()

    def load(self, module: str) -> Any:
        """Import one tool module, keeping the selected surface unchanged."""

        is_new = module not in self._loaded_modules
        full_name = f"{__package__}.{module}"
        try:
            loaded = sys.modules.get(full_name) if not is_new else None
            if loaded is None:
                loaded = _import_tool_module(module)
                self._loaded_modules.add(module)
            return loaded
        finally:
            if is_new or self._sync_signature != self._current_sync_signature():
                self._sync()

    def load_many(self, modules: Iterable[str]) -> None:
        """Import multiple tool modules and synchronize the active surface once."""

        loaded_any = False
        try:
            for module in modules:
                is_new = module not in self._loaded_modules
                if is_new:
                    loaded_any = True
                full_name = f"{__package__}.{module}"
                loaded = sys.modules.get(full_name) if not is_new else None
                if loaded is None:
                    _import_tool_module(module)
                    self._loaded_modules.add(module)
        finally:
            if loaded_any or self._sync_signature != self._current_sync_signature():
                self._sync()

    def lookup(self, name: str) -> Any | None:
        """The registered server tool, visible or hidden."""

        return _tool_manager()._tools.get(name) or self.hidden.get(name)

    def registered(self) -> dict[str, Any]:
        """Every registered tool, visible and hidden."""

        return {**_tool_manager()._tools, **self.hidden}

    def full_parameters(self, name: str) -> dict[str, Any] | None:
        """Return a deep copy of the uncompacted inputSchema for ``name``."""
        params = self._full_parameters.get(name)
        return copy.deepcopy(params) if params is not None else None

    def _sync(self) -> None:
        from .tool_docstrings import compact_input_schema, compact_wire_description

        tools = _tool_manager()._tools
        for name, tool in (*tools.items(), *self.hidden.items()):
            if name not in self._full_descriptions:
                self._full_descriptions[name] = tool.description
            if name not in self._full_parameters:
                self._full_parameters[name] = copy.deepcopy(tool.parameters or {})
        allowed = _allowed_names(self.mode, self.profiles)
        for name in tuple(tools):
            if name not in allowed:
                self.hidden[name] = tools.pop(name)
        for name in tuple(self.hidden):
            if name in allowed:
                tools[name] = self.hidden.pop(name)
        verbose_docs = _truthy_env("KINOCUT_VERBOSE_TOOL_DOCS")
        compact_schemas = _truthy_env("KINOCUT_COMPACT_SCHEMAS")
        render_key = (verbose_docs, compact_schemas)
        for name, tool in (*tools.items(), *self.hidden.items()):
            if self._tool_render_state.get(name) == render_key and name in self.catalog:
                continue
            full_desc = self._full_descriptions.get(name, tool.description)
            effective_desc = full_desc if verbose_docs else compact_wire_description(full_desc)
            tool.description = effective_desc
            full_params = self._full_parameters[name]
            tool.parameters = compact_input_schema(full_params) if compact_schemas else copy.deepcopy(full_params)
            properties = full_params.get("properties") or {}
            param_help = " ".join(
                str(spec.get("description") or "") for spec in properties.values() if isinstance(spec, dict)
            )
            self.catalog[name] = {
                "name": name,
                "description": _with_user_language(name, effective_desc or ""),
                "required_params": list(full_params.get("required", [])),
                "parameter_text": f"{param_help} {full_desc or ''}".strip(),
            }
            self._tool_render_state[name] = render_key
        self._sync_signature = self._current_sync_signature()


SURFACE = ToolSurface()


def configure_tool_surface(raw: str | None = None) -> None:
    """Load and register the requested MCP surface."""

    SURFACE.select(raw)


def load_operation_tool(name: str) -> Any:
    """Return the live server tool object for a registry operation.

    Imports the operation's module on demand (its siblings stay hidden) and
    resolves the tool whether it is visible or hidden.  Family dispatch uses
    this to run the exact registered tool — same wrapped handler, same
    argument contract — without exposing the hidden direct name on the wire.
    """

    module = TOOL_MODULE_BY_NAME.get(name)
    if module is None:
        raise KeyError(name)
    SURFACE.load(module)
    tool = SURFACE.lookup(name)
    if tool is None:
        raise RuntimeError(f"operation {name} registered no MCP tool")
    return tool


def ensure_tool_loaded(name: str) -> Any:
    """Import one tool's module for compatibility imports and return it."""

    module = TOOL_MODULE_BY_NAME.get(name)
    if module is None:
        raise AttributeError(name)
    return getattr(SURFACE.load(module), name)


def discovery_catalog(modules: Iterable[str] = TOOL_NAMES_BY_MODULE) -> list[dict[str, Any]]:
    """Load registration metadata only for the modules being searched."""

    modules_tuple = tuple(modules)
    SURFACE.load_many(modules_tuple)
    return [
        SURFACE.catalog[name]
        for module in modules_tuple
        for name in TOOL_NAMES_BY_MODULE[module]
        if name in SURFACE.catalog
    ]


def active_mode() -> str:
    return SURFACE.mode
