"""Where Tuxly keeps its own files, and how they are kept away from other users."""

import os
from pathlib import Path


def data_folder() -> Path:
    data = os.environ.get("XDG_DATA_HOME", "")
    # The XDG standard says to ignore a path that is not absolute.
    base = Path(data) if data.startswith("/") else Path.home() / ".local/share"
    return base / "tuxly"


def make_private(file: Path) -> None:
    """Create the file if it isn't there, and make sure that only the user can read it.

    SQLite would let other users read a new file. The files it puts next to a database get the
    permissions of the database.
    """
    file.parent.mkdir(parents=True, exist_ok=True)
    file.parent.chmod(0o700)
    os.close(os.open(file, os.O_CREAT | os.O_RDWR, 0o600))
    file.chmod(0o600)
