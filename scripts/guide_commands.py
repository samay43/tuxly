"""Finds the commands in docs/guide/ and runs them, so that the chapters stay correct.

A command is each line of a ```bash block, and in tables each cell of a column named "Fedora",
"Ubuntu and Debian" or "Linux command" that is nothing but `code`. The commands of a chapter run
from top to bottom in one shell with an empty home folder, as a reader would type them.

They install packages and delete files, so `scripts/distro-tests.sh guide` runs them in a
container, with a test user who may use sudo without a password. brain/tests/test_guide.py checks
the rest.
"""

import os
import platform
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "guide"
SWITCH = "TUXLY_DISTRO_TESTS"
BOTH = ("fedora", "ubuntu")
COLUMNS = {"Fedora": ("fedora",), "Ubuntu and Debian": ("ubuntu",), "Linux command": BOTH}
# Every other column a table may have. An unknown one could be a misspelt column of commands.
OTHER_COLUMNS = {
    *("What you want", "In PowerShell", "On Windows", "On Linux", "What is in it", "Key"),
    *("What it does", "Letter", "For a file", "For a folder", "Number", "Rights"),
    *("Often used for", "Language"),
}

# Commands that can't run in a container, and why. They are not checked, only listed.
NOT_RUN = {
    "xdg-open .": "it opens a window",
    "code .": "it opens a window, and Visual Studio Code is a large download",
    "nano todo.txt": "it needs someone at the keyboard",
    "man ls": "the images leave out the manual pages",
    "flatpak uninstall org.videolan.VLC": "the app was not installed, because it is large",
}

_LARGE = "it would download hundreds of megabytes, so this stops after the plan"
_LARGE_APP = "it would download hundreds of megabytes, so this only checks that the app exists"
_ALL_UPDATES = "it would download every update for the image, so this stops after the plan"
_NO_ANSWERS = (
    "it asks for a file name and a passphrase, which are options here. It also makes ~/.ssh by "
    "itself, but only in the account's own home folder, not in the empty one that is used here"
)
_NO_POLKIT = "a container can't ask for permission to change it for all users"


def _dnf_plan(command: str, answers: str = "Operation aborted by the user") -> str:
    """dnf ends with 1 when it is told to answer no, so what it says has to show that it worked."""
    return f"({command} --assumeno 2>&1 || true) | tee /dev/stderr | grep -E '{answers}'"


# Commands that run in a slightly different form, and why.
RUN_INSTEAD = {
    "sudo dnf upgrade": (
        _dnf_plan("sudo dnf upgrade", "Operation aborted by the user|Nothing to do"),
        _ALL_UPDATES,
    ),
    "sudo apt upgrade": ("sudo apt upgrade --simulate", _ALL_UPDATES),
    "flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo": (
        "flatpak remote-add --user --if-not-exists flathub "
        "https://dl.flathub.org/repo/flathub.flatpakrepo",
        _NO_POLKIT,
    ),
    "flatpak install flathub org.videolan.VLC": (
        "flatpak remote-info --user flathub org.videolan.VLC",
        _LARGE_APP,
    ),
    'ssh-keygen -t ecdsa -b 384 -C "you@example.com"': (
        "mkdir -m 700 ~/.ssh && "
        'ssh-keygen -t ecdsa -b 384 -C "you@example.com" -f ~/.ssh/id_ecdsa -N ""',
        _NO_ANSWERS,
    ),
    "sudo dnf install dotnet-sdk-10.0": (_dnf_plan("sudo dnf install dotnet-sdk-10.0"), _LARGE),
    "sudo apt install dotnet-sdk-10.0": ("sudo apt install --simulate dotnet-sdk-10.0", _LARGE),
    "sudo dnf install java-latest-openjdk-devel": (
        _dnf_plan("sudo dnf install java-latest-openjdk-devel"),
        _LARGE,
    ),
    "sudo apt install default-jdk": ("sudo apt install --simulate default-jdk", _LARGE),
}

# A desktop makes these when someone logs in for the first time.
HOME_FOLDERS = {"Documents", "Downloads"}
# What a chapter means to leave in the home folder. Anything else shows that a command such as
# `rm` ended without an error, but didn't do what the chapter says.
LEFT_BEHIND = {"5-dev-tools.md": {"my-python-app", "my-node-app"}}


@dataclass(frozen=True)
class Command:
    text: str
    on: tuple[str, ...]


def chapters() -> list[Path]:
    return sorted(GUIDE.glob("[0-9]-*.md"))


def cells(row: str) -> list[str]:
    """The cells of one table row. `\\|` is a | inside a cell."""
    parts = re.split(r"(?<!\\)\|", row.strip().strip("|"))
    return [part.strip().replace(r"\|", "|") for part in parts]


def commands(markdown: str) -> list[Command]:
    """All commands, in order. Stops at anything that could hide one, instead of skipping it."""
    found = []
    fence = None
    header: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("```"):
            fence = None if fence is not None else line[3:]
            if fence not in (None, "bash", "text"):
                raise ValueError(f"A block must be bash or text: {line!r}")
        elif fence is not None:
            if fence == "bash" and line.strip():
                found.append(Command(line, BOTH))
        elif re.match(r"[\s>]*(```|~~~)|[\s>]+\||\t| {4}", line):
            raise ValueError(f"A block or table must start at the edge, a block with ```: {line!r}")
        elif not line.startswith("|"):
            header = []
        elif not header:
            header = cells(line)
            if unknown := set(header) - COLUMNS.keys() - OTHER_COLUMNS:
                raise ValueError(f"Add these to the known columns: {sorted(unknown)}")
        else:
            for column, cell in zip(header, cells(line), strict=True):
                code = re.fullmatch(r"`([^`]+)`", cell)
                if column in COLUMNS and code:
                    found.append(Command(code[1], COLUMNS[column]))
    if fence is not None:
        raise ValueError("The last block has no end.")
    return found


def script(texts: list[str]) -> str:
    """Runs the commands one by one, says yes to all questions, and stops at the first failure."""
    lines = ["set -o pipefail"]
    for text in texts:
        lines += [
            f"echo {shlex.quote('$ ' + text)}",
            # Each gets its own answers, because dnf also reads those meant for the next one.
            f"{{ {text}\n}} < <(yes)",
            'code=$?; if [ "$code" != 0 ]; then echo "This ended with $code."; exit 1; fi',
        ]
    # Without this line, an `exit` in a chapter would look as if the rest had worked.
    return "\n".join([*lines, f'echo "All {len(texts)} commands worked."', ""])


def run(texts: list[str], home: Path) -> bool:
    """Run commands in one shell, with `home` as its home folder."""
    done = subprocess.run(
        ["bash", "-c", script(texts)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        cwd=home,
        env={**os.environ, "HOME": str(home)},
        timeout=900,
    )
    print(done.stdout, flush=True)
    return done.returncode == 0 and done.stdout.endswith(f"All {len(texts)} commands worked.\n")


def works(chapter: str, texts: list[str]) -> bool:
    with tempfile.TemporaryDirectory(prefix="guide-") as folder:
        home = Path(folder)
        for name in HOME_FOLDERS:
            (home / name).mkdir()
        if not run(texts, home):
            return False
        left = {path.name for path in home.iterdir() if not path.name.startswith(".")}
    expected = HOME_FOLDERS | LEFT_BEHIND.get(chapter, set())
    if left != expected:
        print(f"The home folder has {sorted(left)}, but should have {sorted(expected)}.")
    return left == expected


def main() -> int:
    if os.environ.get(SWITCH) != "1" or os.geteuid() == 0:
        print("Start this with scripts/distro-tests.sh, in a container.", file=sys.stderr)
        return 2
    distribution = platform.freedesktop_os_release()["ID"]
    assert distribution in BOTH, f"The guide has no commands for {distribution}."
    failed = []
    for chapter in chapters():
        print(f"\n=== {chapter.name}\n")
        texts = []
        for command in commands(chapter.read_text(encoding="utf-8")):
            if distribution not in command.on:
                continue
            if command.text in NOT_RUN:
                print(f"Not run: {command.text}\n  because {NOT_RUN[command.text]}")
                continue
            text, reason = RUN_INSTEAD.get(command.text, (command.text, ""))
            if reason:
                print(f"Changed: {command.text}\n  to {text}\n  because {reason}")
            texts.append(text)
        if not texts or not works(chapter.name, texts):
            failed.append(chapter.name)
    print(f"\nFailed: {', '.join(failed)}" if failed else "\nEvery chapter worked.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
