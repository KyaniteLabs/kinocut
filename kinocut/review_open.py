"""Open the Edit Bay on a clip: put the clip beside the review page and hand the page to the browser.

The review page shows ``?media=<file>`` when the file sits next to ``review.html`` under a plain name,
so a clip opened this way is linked in as ``media.<ext>`` and never copied or moved.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import webbrowser
from pathlib import Path
from typing import Any

from .data_dirs import crush_home
from .errors import MCPVideoError
from .ffmpeg_helpers import _validate_input_path
from .publication._ledger import owns_identity, record_symlink_identity, unlink_identity

MEDIA_LINK = re.compile(r"^media(\.[a-z0-9]{1,5})?$")


def _media_name_taken(name: str) -> MCPVideoError:
    """The typed refusal when a name beside the page is held by a file that is not Kinocut's link."""
    return MCPVideoError(
        f"{name} in the review folder is a file of your own, not a clip Kinocut linked; rename or move it",
        error_type="validation_error",
        code="media_name_taken",
    )


def review_dir() -> Path:
    """Where the bay lives when no directory is named: Kinocut's own review folder."""
    return crush_home() / "review"


def clear_media(page_dir: Path) -> None:
    """Drop the links earlier openings left, and nothing else that lives in the folder.

    A link goes only when the ledger proves Kinocut made this very link, judged by the identity
    the inspection took, and the path still holds that very link when it is removed; a link of
    the user's own, or one swapped in meanwhile, is never touched by any of these names.
    """
    if not page_dir.is_dir():
        return
    for stale in page_dir.iterdir():
        if stale.is_symlink() and MEDIA_LINK.fullmatch(stale.name):
            try:
                current = os.lstat(stale)
            except OSError:  # gone since the listing
                continue
            if owns_identity(str(stale), current):
                unlink_identity(str(stale), current)


def forget_page(page_dir: Path) -> None:
    """Drop the page and font sheet Kinocut itself wrote earlier, so the bay can be written again.

    Only files the output ledger proves Kinocut wrote go, judged by the identity the inspection
    took, and removed only while that very file still stands there. Anything else by those names
    stays, and the writer's own guard then refuses to replace it.
    """
    for name in ("review.html", "kinocut-fonts.css"):
        page = page_dir / name
        try:
            current = os.lstat(page)
        except OSError:  # nothing there to forget
            continue
        if not stat.S_ISREG(current.st_mode):  # a link of the user's: never gone through to judge it Kinocut's
            continue
        if owns_identity(str(page), current):
            unlink_identity(str(page), current)


def link_media(page_dir: Path, media: str) -> dict[str, Any]:
    """Validate *media* and link it beside the page as ``media.<ext>``."""
    resolved = Path(_validate_input_path(media, record_operation=False))
    suffix = re.sub(r"[^a-z0-9]", "", resolved.suffix.lower())[:5] or "mp4"
    page_dir.mkdir(parents=True, exist_ok=True)
    clear_media(page_dir)
    link = page_dir / f"media.{suffix}"
    # lexists, not exists: a dangling link of the user's owns its name all the same.
    if os.path.lexists(link):
        raise _media_name_taken(link.name)
    try:
        os.symlink(resolved, link)
    except FileExistsError:  # a file of the user's took the name after the check: it stays, Kinocut refuses
        raise _media_name_taken(link.name) from None
    try:
        made = os.lstat(link)  # the identity of the very link Kinocut made, taken first
        target_now = os.readlink(link)  # the name read second: what stands there now must be that link
    except OSError:  # gone, or a file of the user's took the name between the creation and this check
        raise _media_name_taken(link.name) from None
    if target_now != os.fspath(resolved):  # a rival took the name between the two: it stays, Kinocut refuses
        raise _media_name_taken(link.name) from None
    record_symlink_identity(str(link), made)  # that stat, never a second look at the name
    return {"path": str(resolved), "link": str(link), "name": link.name}


def open_page(html_path: str, media_name: str | None = None) -> dict[str, Any]:
    """Hand the page to the desktop's browser. Over ssh there is no desktop to hand it to.

    Windows and macOS have no display variable to ask, so a session there is taken at its word until the
    browser refuses.
    """
    page = Path(html_path).resolve()
    url = page.as_uri() + (f"?media={media_name}" if media_name else "")
    graphical = sys.platform.startswith("win") or sys.platform == "darwin"
    graphical = graphical or any(os.environ.get(key) for key in ("DISPLAY", "WAYLAND_DISPLAY"))
    try:
        opened = bool(graphical and webbrowser.open(url, new=2))
    except OSError:  # a session with no desktop to hand the page to
        opened = False
    return {"html_path": str(page), "url": url if opened else None, "opened": opened}
