"""Who owns what the server saves in data/.

On a Linux host the server runs as root and scripts/agent/review.sh as the
user, and both save in data/. A folder or file root creates there would be
root's, and some are private to it (``tempfile`` makes them 0600 or 0700).
docker-entrypoint.sh hands over what was saved before the server started.
"""

import os
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger(__name__)


def make_folder(folder: Path) -> None:
    """Create ``folder`` and the folders above it that are missing, each with
    the owner of the one it is in."""
    missing = [p for p in (folder, *folder.parents) if not p.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    for path in (*reversed(missing), folder):
        match_parent_owner(path)


def match_parent_owner(path: Path) -> None:
    """Give ``path`` the owner and group of the folder it is in. Only root can,
    so for any other user it does nothing. On macOS a container sees one owner
    everywhere, so nothing changes there. An error is logged, not raised: the
    file is saved all the same."""
    if os.geteuid() != 0:
        return
    try:
        have, want = path.lstat(), path.parent.stat()
        if (have.st_uid, have.st_gid) != (want.st_uid, want.st_gid):
            os.chown(path, want.st_uid, want.st_gid, follow_symlinks=False)
    except OSError:
        logger.warning("couldn't give %s its folder's owner", path, exc_info=True)
