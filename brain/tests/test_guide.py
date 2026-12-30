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

| What you want | On Windows | Fedora | Ubuntu and Debian |
|---|---|---|---|
| Install | `winget install x` | `sudo dnf install x` | `sudo apt install x` |
| Set up | | `dnf` does it | `apt list \\| cat` |

| What you want | Linux command |
|---|---|
| Where | `pwd` |
"""


def test_all_chapters_are_there():
    assert [name[0] for name in CHAPTERS] == ["1", "2", "3", "4", "5"]
    index = (guide.GUIDE / "README.md").read_text(encoding="utf-8")
    assert re.findall(r"\]\((\S+\.md)\)", index) == [*CHAPTERS, "SOURCES.md"]


def test_finds_the_commands():
    def on(distribution):
        return [command.text for command in guide.commands(SAMPLE) if distribution in command.on]

    assert on("fedora") == ["mkdir a", "cd a", "sudo dnf install x", "pwd"]
    assert on("ubuntu") == ["mkdir a", "cd a", "sudo apt install x", "apt list | cat", "pwd"]


@pytest.mark.parametrize(
    "markdown",
    [
        "- a list\n\n  ```bash\n  false\n  ```\n",
        "> ```bash\n> false\n> ```\n",
        "~~~bash\nfalse\n~~~\n",
        "```sh\nfalse\n```\n",
        "```\nfalse\n```\n",
        "```bash\nfalse\n",
        "Text\n\n    false\n",
        "| What you want | Ubuntu |\n|---|---|\n| Fail | `false` |\n",
        "  | What you want | Fedora |\n  |---|---|\n  | Fail | `false` |\n",
    ],
)
def test_never_skips_a_command_silently(markdown):
    with pytest.raises(ValueError):
        guide.commands(markdown)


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


@each_chapter
def test_a_folder_is_only_removed_after_a_warning(name):
    """If the reader already has a folder with that name, they would delete their own files."""
    before, removes, _ = CHAPTERS[name].partition("\nrm -r -I ")
    if removes:
        assert "If `mkdir` says that the folder exists, stop" in before
        assert "\nrm -r -I tuxly-practice\n" in CHAPTERS[name]


def _sources() -> dict[str, str]:
    """The address of each source in SOURCES.md, with the rest of its row."""
    text = (guide.GUIDE / "SOURCES.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| \[[^]]+\]\((https://[^)]+)\)(.*)$", text, re.MULTILINE)
    header = re.findall(r"^\| (?!Source |---).*$", text, re.MULTILINE)
    assert len(rows) == len(header), "Every row must start with a link to the source."
    return dict(rows)


def _source_of(link: str) -> list[str]:
    return [source for source in _sources() if f"{link.rstrip('/')}/".startswith(source)]


def test_every_source_has_a_credit_and_a_licence():
    for source, row in _sources().items():
        # Without the slash, "https://example.org" would also cover "https://example.org.evil".
        assert source.endswith("/")
        credit, licence = guide.cells(row)[-2:]
        assert credit
        assert re.search(r"\]\(https://\S+\)", licence), f"{source}: where does it say so?"


def _links(markdown: str) -> list[str]:
    """Every web address outside code, in whatever way Markdown lets someone write it."""
    text = re.sub(r"^```.*?^```$|`[^`\n]+`", "", markdown, flags=re.MULTILINE | re.DOTALL)
    found = re.findall(r"(?:https?://|\bwww\.)[^\s<>()\[\]\"|]+", text, re.IGNORECASE)
    return [link.rstrip(".,;:!?'*_") for link in found]


def test_finds_every_kind_of_link():
    markdown = """\
[a](https://a.org/x) [b](<https://b.org>) [c][1] <https://c.org> and https://d.org/y. "http://e.org"
www.f.org [g](https://g.org "title") `https://code.org`

[1]: https://h.org

```bash
curl https://block.org
```
"""
    links = [link.partition(".org")[0][-1] for link in _links(markdown)]
    assert links == ["a", "b", "c", "d", "e", "f", "g", "h"]


@pytest.mark.parametrize("name", ["README.md", *CHAPTERS])
def test_every_link_is_a_listed_source(name):
    links = _links((guide.GUIDE / name).read_text(encoding="utf-8"))
    assert [link for link in links if len(_source_of(link)) != 1] == []


def test_every_source_is_used():
    links = _links("\n".join(CHAPTERS.values()))
    assert _sources().keys() - {source for link in links for source in _source_of(link)} == set()


def test_exceptions_are_still_needed():
    assert (guide.NOT_RUN.keys() | guide.RUN_INSTEAD.keys()) - EVERY_COMMAND == set()
