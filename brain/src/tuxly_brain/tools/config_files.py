"""Reads and edits a few kinds of config files, always with a backup."""

import difflib
import hashlib
import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path

from . import memory_store
from .base import (
    Change,
    ChangeTool,
    Effect,
    NothingDone,
    Tool,
    ToolFailed,
    ToolInputError,
    ToolRefused,
)
from .changing import REASON, check_reason, home, home_path, new_file_mode, short
from .redact import HIDDEN, redact
from .root_helper import ask_helper
from .runner import is_there, section

MAX_BYTES = 64 * 1024
MAX_DIFF_LINES = 200

# The helper has the same list, and also checks what is written.
ROOT_FILES = {
    r"/etc/hosts": ("medium", "It decides which computers some names lead to."),
    r"/etc/default/grub": ("high", "A mistake here can stop the computer from starting."),
    r"/etc/NetworkManager/conf\.d/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.conf": (
        "medium",
        "It is used after the NetworkManager service is restarted.",
    ),
    r"/etc/systemd/logind\.conf\.d/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.conf": (
        "medium",
        "It is used after the computer is restarted.",
    ),
}
GRUB = "/etc/default/grub"
# Where the helper keeps old versions. Only root can read or change them.
ROOT_BACKUPS = "/var/backups/tuxly"

HOME_FILES = {
    ".bashrc", ".bash_profile", ".bash_aliases", ".profile", ".zshrc", ".zprofile", ".inputrc",
    ".gitconfig", ".vimrc", ".nanorc", ".tmux.conf", ".Xresources",
}  # fmt: skip
CONFIG_ENDINGS = {
    ".conf", ".ini", ".toml", ".yaml", ".yml", ".json", ".jsonc", ".cfg", ".css", ".kdl", ".lua",
    ".fish", ".list", ".dirs", "",
}  # fmt: skip
# Programs keep logins next to their settings, so leave out whatever looks like one.
PRIVATE = re.compile(
    r"token|secret|credential|cookie|password|passwd|session|account|oauth|auth|wallet|keyring|"
    r"keys?\b|login|hosts\.ya?ml|history|"
    r"chrom|brave|edge|vivaldi|opera|firefox|mozilla|thunderbird|signal|discord|slack|telegram|"
    r"element|rclone|gcloud|^op$|^gh$|^glab|1password|bitwarden|keepass|docker|containers|kube|"
    r"github-copilot|^tuxly$",
    re.I,
)


def _find(path: str) -> tuple[Path, bool]:
    """Return the file and whether it needs root. Refuses files that are not on the lists."""
    if isinstance(path, str) and any(re.fullmatch(pattern, path) for pattern in ROOT_FILES):
        return Path(path), True
    file = home_path(path)
    parts = file.relative_to(home()).parts
    if len(parts) == 1 and parts[0] in HOME_FILES:
        return file, False
    if len(parts) >= 2 and parts[0] == ".config":
        if any(PRIVATE.search(part) for part in parts[1:]):
            raise ToolRefused(f"{short(file)} could hold logins or private data.")
        if file.suffix in CONFIG_ENDINGS:
            return file, False
    raise ToolRefused(
        f"{path} is not a config file that Tuxly can use. Allowed: text files in ~/.config, common "
        "ones such as ~/.bashrc, /etc/hosts, /etc/default/grub, and .conf files in "
        "/etc/NetworkManager/conf.d and /etc/systemd/logind.conf.d."
    )


def _read(file: Path) -> bytes | None:
    try:
        if not file.exists() and not file.is_symlink():
            return None
        if not file.is_file():
            raise ToolRefused(f"{file} is not an ordinary file.")
        with file.open("rb") as opened:
            data = opened.read(MAX_BYTES + 1)
    except OSError as error:
        raise ToolFailed(f"{file} can't be read: {error.strerror}") from None
    if len(data) > MAX_BYTES:
        raise ToolRefused(f"{file} is too large to be edited here.")
    return data


def _text(file: Path, data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolRefused(f"{file} is not a text file.") from None
    return text


def read_config_file(path: str) -> str:
    file, _ = _find(path)
    data = _read(file)
    if data is None:
        raise ToolFailed(f"{path} doesn't exist.")
    return section(path, _text(file, data))


def _new_content(old: str | None, old_text: str, new_text: str) -> str:
    for name, text in (("old_text", old_text), ("new_text", new_text)):
        if not isinstance(text, str) or len(text) > MAX_BYTES:
            raise ToolInputError(f"{name} must be text")
        if not all(char.isprintable() or char in "\n\t" for char in text):
            raise ToolInputError(f"{name} must be plain text")
    if HIDDEN in new_text:
        raise ToolRefused(f"{HIDDEN} stands for something Tuxly left out, so it can't be written.")
    if not old_text:
        if not new_text:
            raise ToolInputError("new_text is empty, so there is nothing to add")
        before = old or ""
        if before and not before.endswith("\n"):
            before += "\n"
        return before + new_text + ("" if new_text.endswith("\n") else "\n")
    count = (old or "").count(old_text)
    if count != 1:
        raise ToolInputError(
            f"old_text is in the file {count} times, but must be there exactly once. Read the file "
            "and copy the lines exactly"
        )
    return (old or "").replace(old_text, new_text)


def _diff(path: str, old: str, new: str) -> str:
    """What the user approves, so it is always shown in full and without hiding anything."""
    lines = list(
        difflib.unified_diff(
            old.splitlines(), new.splitlines(), f"{path} (now)", f"{path} (new)", lineterm=""
        )
    )
    if len(lines) > MAX_DIFF_LINES:
        raise ToolRefused("this changes too many lines at once to be checked. Make smaller edits.")
    # A file can already have characters that move the cursor and so hide a part of the change.
    return "\n".join(
        "".join(char if char.isprintable() or char == "\t" else "\ufffd" for char in line)
        for line in lines
    )


def backups_folder() -> Path:
    return memory_store.memory_path().parent / "backups"


def _back_up(file: Path, current: bytes) -> str:
    """Copy a file to Tuxly's own folder, and make sure that the copy is right."""
    try:
        base = backups_folder()
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=base))
        backup = folder / file.name
        shutil.copy2(file, backup)
        right = backup.read_bytes() == current
    except OSError as error:
        raise NothingDone(f"{file} was not changed, because the backup failed: {error}") from None
    if not right:
        raise NothingDone(f"{file} has changed since it was shown. Nothing was written.")
    return str(backup)


def _undo_command(file: Path, backup: str, needs_root: bool) -> str:
    command = shlex.join([*(["sudo"] if needs_root else []), "cp", backup, str(file)])
    if str(file) != GRUB:
        return command
    # The file alone does nothing until the boot menu is made from it again.
    if is_there("update-grub"):
        return f"{command} && sudo update-grub"
    return f"{command} && sudo grub2-mkconfig -o /boot/grub2/grub.cfg"


def _write_own(
    file: Path, content: str, current: bytes | None, backup: str | None = None
) -> str | None:
    """Replace a file of the user. Returns the path of the backup, if there was an old version.

    `backup` is where the old version already is, if a plan has saved it before.
    """
    if _read(file) != current:
        raise NothingDone(f"{file} has changed since it was shown. Nothing was written.")
    if current is not None and backup is None:
        backup = _back_up(file, current)
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        # Written next to the file and then renamed, so there is never a half-written one.
        descriptor, temporary = tempfile.mkstemp(dir=file.parent, prefix=".tuxly-")
        try:
            with open(descriptor, "w", encoding="utf-8", newline="") as opened:
                opened.write(content)
            if current is None:
                os.chmod(temporary, new_file_mode())
            else:
                shutil.copystat(file, temporary)
                os.utime(temporary)
            os.replace(temporary, file)
        except BaseException:
            os.unlink(temporary)
            raise
    except OSError as error:
        raise ToolFailed(f"{file} could not be written: {error}") from None
    return backup


def _note_text(reason: str) -> str:
    if not reason:
        return "Changed as approved."
    return f"The reason, in the model's words: {redact(reason)}"


def _save_note(path: str, reason: str, backup: str | None) -> str:
    """The change is already made, so a problem with the memory must not look like a failure."""
    try:
        memory_store.save_note(f"Edited {path}", _note_text(reason), backup)
    except ToolFailed as error:
        return f"This could not be noted in Tuxly's memory: {error}"
    return "The change is noted in Tuxly's memory."


def edit_config_file(path: str, new_text: str, reason: str, old_text: str = "") -> Change:
    file, needs_root = _find(path)
    reason = check_reason(reason)
    current = _read(file)
    old = None if current is None else _text(file, current)
    new = _new_content(old, old_text, new_text)
    if new == (old or "") or len(new.encode()) > MAX_BYTES:
        raise ToolInputError("the file would not change, or would become too large")
    shown = str(file) if needs_root else short(file)
    diff = _diff(shown, old or "", new)
    # A copy that Tuxly made itself, and the old version that can be put back. For a file of the
    # system they differ: only the helper's backup is safe from other programs of this user.
    saved: str | None = None
    old_version: str | None = None

    def back_up() -> str:
        nonlocal saved
        saved = _back_up(file, current or b"")
        return saved

    def write() -> str | None:
        if not needs_root:
            return _write_own(file, new, current, saved)
        return ask_helper(
            "write_file",
            path=str(file),
            content=new,
            expected_sha256=None if current is None else hashlib.sha256(current).hexdigest(),
        ).backup

    def make() -> str:
        nonlocal old_version
        backup = old_version = write()
        lines = [f"Wrote {shown}."]
        if backup:
            lines.append(f"Backup of the old version: {backup}")
            lines.append(f"To undo it: {_undo_command(file, backup, needs_root)}")
        else:
            lines.append("It is a new file, so there is no backup. To undo it, delete the file.")
        lines.append(_save_note(shown, reason, backup))
        if shown == GRUB:
            try:
                ask_helper("rebuild_boot_menu")
                lines.append("The boot menu was rebuilt. It is used from the next startup.")
            except ToolFailed as error:
                raise ToolFailed(
                    "\n".join([*lines, f"But the boot menu was not rebuilt: {error}"])
                ) from None
        return "\n".join(lines)

    if needs_root:
        risk, note = next(
            value for pattern, value in ROOT_FILES.items() if re.fullmatch(pattern, shown)
        )
    else:
        risk, note = "medium", "It belongs to your user and is used by the programs you start."
    action = "Creates" if current is None else "Changes"
    kept = "" if current is None else " The old version is saved as a backup first."
    return Change(
        command=f"write {shown}" + (" && rebuild the boot menu" if shown == GRUB else ""),
        explanation=f"{action} {shown} as shown below.{kept} {note}",
        risk=risk,
        needs_root=needs_root,
        make=make,
        reason=reason,
        details=diff,
        needs_backup=shown == GRUB,
        backup=None if current is None else back_up,
        old_version=lambda: old_version if needs_root else old_version or saved,
    )


def _edited(path: str, new_text: str, old_text: str = "") -> Effect:
    file, needs_root = _find(path)
    current = _read(file)
    new = _new_content(None if current is None else _text(file, current), old_text, new_text)
    shown = str(file) if needs_root else short(file)
    delete = f"delete the file {shown}"
    is_grub = shown == GRUB

    def check(result: str) -> None:
        if _read(file) != new.encode():
            raise ToolFailed(f"{shown} doesn't have the new content.")

    def undo_now(old_version: str | None) -> str:
        now = _read(file)
        if now == current:
            return ""
        if now != new.encode():
            other = "because something else changed it too"
            if current is None:
                return f"look at {shown} by hand, {other}"
            # Without an old version nothing was written, so all of this is someone else's.
            return f"compare {shown} with {old_version} by hand, {other}" if old_version else ""
        if current is None:
            return delete
        return f"run `{_undo_command(file, old_version, needs_root)}`" if old_version else undo

    undo = f"put the backup of {shown} back"
    if needs_root:
        undo += f", which is in {ROOT_BACKUPS}"
    if is_grub:
        undo += ", and rebuild the boot menu"
    return Effect(
        action=f"{'create' if current is None else 'change'} {shown}",
        expected=f"{shown} has exactly the new content",
        unchecked=(
            "the boot menu itself. The helper reports whether rebuilding it worked, and how it "
            "looks shows at the next startup"
            if is_grub
            else ""
        ),
        undo=delete if current is None else undo,
        check=check,
        undo_now=undo_now,
    )


READ = Tool(
    name="read_config_file",
    description=(
        "Read one config file: a text file in ~/.config, a common one such as ~/.bashrc, "
        "/etc/hosts, /etc/default/grub, or a .conf file in /etc/NetworkManager/conf.d or "
        "/etc/systemd/logind.conf.d. Files that could hold logins are refused."
    ),
    progress="reading a config file",
    finished="read a config file",
    input_schema={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    },
    func=read_config_file,
)

TOOL = ChangeTool(
    name="edit_config_file",
    description=(
        "Change one of the files that read_config_file can read, or create a new one in the same "
        "places. Read the file first. The person sees the changed lines, and it happens only if "
        "they say yes. A backup is made and noted in memory. For /etc/default/grub, the boot "
        "menu is rebuilt too."
    ),
    progress="preparing a change to a config file",
    finished="changed a config file",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "old_text": {
                "type": "string",
                "description": (
                    "The exact text to replace, which must be in the file once. Leave it out to "
                    "add new_text at the end, or to create the file."
                ),
                "default": "",
            },
            "new_text": {"type": "string", "description": "The text to put there."},
            "reason": REASON,
        },
        "required": ["path", "new_text", "reason"],
        "additionalProperties": False,
    },
    plan=edit_config_file,
    effect=_edited,
)
