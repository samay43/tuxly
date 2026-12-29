"""The guide in docs/guide/. Its commands really run in CI: see scripts/guide_commands.py."""

import importlib.util
import re
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "guide_commands.py"
_spec = importlib.util.spec_from_file_location("guide_commands", SCRIPT)
guide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guide)

CHAPTERS = {path.name: path.read_text(encoding="utf-8") for path in guide.chapters()}
COMMANDS = {name: guide.commands(text) for name, text in CHAPTERS.items()}
EVERY_COMMAND = {command.text for found in COMMANDS.values() for command in found}
each_chapter = pytest.mark.parametrize("name", CHAPTERS)

SAMPLE = """\
Text with `ls -l`.

```bash
mkdir a

cd a
```

```text
output
```

| What | On Windows | Fedora | Ubuntu and Debian |
|---|---|---|---|
| Install | `winget install x` | `sudo dnf install x` | `sudo apt install x` |
| Set up | | `dnf` does it | `apt list \\| cat` |

| What | Linux command |
|---|---|
| Where | `pwd` |
"""


def test_all_chapters_are_there():
    assert [name[0] for name in CHAPTERS] == ["1", "2", "3", "4", "5"]
    index = (guide.GUIDE / "README.md").read_text(encoding="utf-8")
    assert re.findall(r"\]\((\S+\.md)\)", index) == list(CHAPTERS)


def test_finds_the_commands():
    def on(distribution):
        return [command.text for command in guide.commands(SAMPLE) if distribution in command.on]

    assert on("fedora") == ["mkdir a", "cd a", "sudo dnf install x", "pwd"]
    assert on("ubuntu") == ["mkdir a", "cd a", "sudo apt install x", "apt list | cat", "pwd"]


@pytest.mark.parametrize(
    ("commands", "worked"),
    [
        (["mkdir a", "cd a", "pwd"], True),
        (["read answer", '[ "$answer" = y ]'], True),
        (["head -c 100000 | wc -c", "read answer", '[ "$answer" = y ]'], True),
        (["false", "true"], False),
        (["false | true"], False),
        (["no-such-command-here"], False),
        (["exit 0", "false"], False),
    ],
)
def test_notices_a_command_that_fails(commands, worked, tmp_path):
    assert guide.run(commands, tmp_path) is worked


@pytest.mark.parametrize(
    ("commands", "worked"),
    [
        (["mkdir practice", "rm -r -I practice"], True),
        (["mkdir practice", "rm -r -I practice < /dev/null"], False),
        (["rmdir Documents"], False),
    ],
)
def test_notices_what_is_left_behind(commands, worked):
    assert guide.works("a chapter", commands) is worked


@each_chapter
def test_has_commands_for_both(name):
    assert {place for command in COMMANDS[name] for place in command.on} == {"fedora", "ubuntu"}


@each_chapter
def test_every_block_says_what_it_is(name):
    # Only ```bash is run. Anything else would look like a command that was checked.
    fences = re.findall(r"^```(.*)$", CHAPTERS[name], re.MULTILINE)
    assert set(fences[::2]) <= {"bash", "text"}
    assert set(fences[1::2]) == {""}


@each_chapter
def test_no_command_is_only_in_the_text(name):
    """A command in a sentence is not run, so it must also be in a block or a table."""
    programs = {command.split()[0] for command in EVERY_COMMAND}
    text = re.sub(r"^```.*?^```$", "", CHAPTERS[name], flags=re.MULTILINE | re.DOTALL)
    # These are there as examples of what not to do.
    warnings = {"rm * .txt", "sudo rm", "chmod 777", "chmod -R", "chown -R", "sudo npm install"}
    unchecked = {
        code
        for code in re.findall(r"`([^`\n]+)`", text)
        if " " in code and code.split()[0] in programs
    }
    assert {code.replace(r"\|", "|") for code in unchecked} - EVERY_COMMAND - warnings == set()


@each_chapter
def test_links_to_official_documentation(name):
    _, _, sources = CHAPTERS[name].partition("\n## Official documentation\n")
    assert re.search(r"\]\(https://\S+\)", sources)


def test_exceptions_are_still_needed():
    assert (guide.NOT_RUN.keys() | guide.RUN_INSTEAD.keys()) - EVERY_COMMAND == set()
