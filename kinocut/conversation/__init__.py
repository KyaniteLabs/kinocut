"""Voice-editing conversation layer (V01 frozen contract): controller, context, time rule, compiler.

Thin over the kernel: the model proposes typed operations, the controller validates them, the
projectstore journal and revision kernel execute. No media engine lives here.
"""

from kinocut.conversation.time_ranges import RangeRejected, frame_at, snap_range, validate_range

__all__ = ["RangeRejected", "frame_at", "snap_range", "validate_range"]
