"""Build ffprobe frame measurements using a lavfi movie input."""

from __future__ import annotations


def movie_source(path: str, tail: str, limit: float | None, start: float = 0.0) -> str:
    """Escape the movie options, then quote them for the outer filtergraph.

    ``start`` skips a hard black leader so the measurement window begins at the
    first picture frame. ``limit`` then bounds how much picture is analysed;
    both are counted from that first picture frame.
    """
    movie_path = "".join("\\" + char if char in "\\':[],;=" else char for char in path)
    quoted_path = "'" + movie_path.replace("'", "'\\''") + "'"
    source = f"movie={quoted_path}"
    offset = max(0.0, float(start))
    if offset > 0:
        trim = f"start={offset:.6f}"
        if limit and limit > 0:
            trim += f":duration={float(limit):.3f}"
        source += f",trim={trim},setpts=PTS-STARTPTS"
    elif limit and limit > 0:
        source += f",trim=duration={float(limit):.3f},setpts=PTS-STARTPTS"
    return f"{source},{tail}"


def frame_tags_command(source: str, tags: str) -> list[str]:
    """Read frame tags along with the metadata needed for range conversion."""
    return [
        "ffprobe",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        source,
        "-show_entries",
        f"frame=pix_fmt,color_range,color_transfer:frame_tags={tags}",
        "-of",
        "json",
    ]
