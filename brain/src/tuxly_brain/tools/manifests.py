"""The files that say what kind of project a folder is, and what Tuxly shows of each.

This is a list of what is read, not of what is forbidden: a file that isn't named here is never
opened, whatever it is called. Of files that are data, only the fields named here are shown.
"""

import json
import re
import shlex
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .redact import HIDDEN, redact

MAX_TEXT = 300
MAX_DEPTH = 6

# Where the path in an address is the name of a public or private repository, and not a secret.
_CODE_HOSTS = ("github.com", "gitlab.com", "codeberg.org")
_ADDRESS = re.compile(r"(\b[a-z][a-z0-9+.-]{0,20}://)([^\s\"'<>|;)]+)", re.I)
_RULES = (
    # NAME=value, as in a shell. Versions such as PYTHON_VERSION=3.15 are useful, and stay.
    (
        re.compile(
            r"(?<![\w$])(?!\w{0,60}VERSION=v?[\d.]{1,20}(?![\w.-]))([A-Z_][A-Z0-9_]{0,80}=)(?!=)"
            r"(?:\"[^\"\n]*\"?|'[^'\n]*'?|[^\s\"';&|]+)"
        ),
        rf"\1{HIDDEN}",
    ),
    (re.compile(r"\b[0-9a-f]{32,}\b", re.I), HIDDEN),
)

# Such as 3.15.2, v24, pypy3.11-7.3.19 or lts/jod.
_VERSION = re.compile(
    r"(?:[a-z]{1,8}-?)?\d{1,3}(?:\.\d{1,3}){0,3}(?:-\d[\d.]{0,8})?|lts/[a-z*]{1,12}"
)


def _address(match: re.Match[str]) -> str:
    """Only the host, because names, paths and queries can all hold a token."""
    sign_in, _, path = match[2].partition("/")
    host = sign_in.rpartition("@")[2]
    if not re.fullmatch(r"(?:[\w-]+\.)+[\w-]+(?::\d+)?|localhost(?::\d+)?", host):
        return f"{match[1]}{HIDDEN}"
    path = re.split(r"[?#]", path)[0]
    if path and host.lower() not in _CODE_HOSTS:
        path = "[...]"
    return f"{match[1]}{host}/{path}" if path else f"{match[1]}{host}"


def clean(text: str) -> str:
    """Take out what could be a secret, also where a general rule can't be sure."""
    text = _ADDRESS.sub(_address, text)
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    text = redact(text)
    return "".join(char if char.isprintable() or char in "\n\t" else "\ufffd" for char in text)


def _pick(value: Any, wanted: Any, depth: int = 0) -> Any:
    """The parts of parsed data that `wanted` names. True means all of it."""
    if isinstance(wanted, dict):
        if not isinstance(value, dict):
            return None
        picked = {name: _pick(value[name], part) for name, part in wanted.items() if name in value}
        return {name: part for name, part in picked.items() if part not in (None, {})}
    if depth > MAX_DEPTH:
        return "[...]"
    if isinstance(value, dict):
        return {clean(str(name)): _pick(part, True, depth + 1) for name, part in value.items()}
    if isinstance(value, list):
        return [_pick(part, True, depth + 1) for part in value]
    if isinstance(value, bool | int | float) or value is None:
        return value
    text = clean(str(value))
    return text if len(text) <= MAX_TEXT else f"{text[:MAX_TEXT]}[...]"


_SIGNS_IN = re.compile(r"pass|pwd|pw\b|secret|token|key|auth|cred|login", re.I)
_SHORT_OPTION = re.compile(
    r"((?<!\S)-[apuHP])(?:\s+(?![-&|;<>])|(?=\S))(?:\"[^\"]*\"?|'[^']*'?|\S+)"
)


def _npm(text: str) -> Any:
    """package.json, with the commands of its scripts made safe."""
    data = json.loads(text)
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if isinstance(scripts, dict):
        data["scripts"] = {name: _script(str(command)) for name, command in scripts.items()}
    return data


def _script(command: str) -> str:
    """A command without what it signs in with. In doubt, only the names of its programs."""
    if _SIGNS_IN.search(command):
        return f"{_programs(command)} {HIDDEN}"
    return _SHORT_OPTION.sub(rf"\1 {HIDDEN}", command)


def _data(parse: Callable[[str], Any], wanted: dict[str, Any]) -> Callable[[str], str]:
    def show(text: str) -> str:
        try:
            data = parse(text)
        except (ValueError, RecursionError) as error:
            # The message of a parser can quote the file, so only the place is passed on.
            place = re.search(r"line \d+", str(error))
            return f"It is damaged and can't be read{f': see {place[0]}' if place else ''}."
        picked = _pick(data, wanted)
        if not picked:
            return "Nothing in it says more about the project."
        lines = (f"{name}: {json.dumps(part, ensure_ascii=False)}" for name, part in picked.items())
        return "\n".join(lines)

    return show


def _requirements(text: str) -> str:
    # Checksums only take space.
    text = re.sub(r"\s--hash=\S+", "", re.sub(r"\\[ \t]*\n", " ", text))
    lines = (re.sub(r"(^|\s)#.*", "", line).strip() for line in text.splitlines())
    return clean("\n".join(filter(None, lines)))


def _version(text: str) -> str:
    words = text.split()[:3]
    if words and all(_VERSION.fullmatch(word) for word in words):
        return " ".join(words)
    return "What it says is not a version number."


# Everything else in a command could be a secret, and no list of patterns finds them all.
PROGRAMS = frozenset(
    "adduser addgroup apk apt apt-get bash bun bundle bunx cargo cd chmod chown cmake composer "
    "conda corepack cp curl deno dnf docker dotnet echo export flask gcc gem git go gradle "
    "groupadd gunicorn install java ln make mamba microdnf mkdir mv mvn next nginx ng node npm "
    "npx php pip pip3 pipenv pnpm poetry pytest python python3 rails rm ruby rustup sed set sh "
    "tar touch tsc unzip useradd uv uvicorn vite wget yarn yum".split()
)
_SHOWN_IN_DOCKERFILES = ("FROM", "WORKDIR", "USER", "EXPOSE", "VOLUME", "COPY", "ADD")
_COMMANDS_IN_DOCKERFILES = ("RUN", "CMD", "ENTRYPOINT", "HEALTHCHECK", "SHELL")
_HEREDOC = re.compile(r"<<-?[\"']?(\w+)")


def _programs(command: str) -> str:
    """Only which well-known programs a command starts, such as "apt-get && pip"."""
    try:
        words = shlex.shlex(command, posix=True, punctuation_chars=True)
        words.whitespace_split = True
        words.commenters = ""
        parts = list(words)
    except ValueError:
        return "[...]"
    found = []
    is_start = True
    for word in parts:
        if word and set(word) <= set("();<>|&"):
            # After "<" and ">" comes a file and not a program.
            is_start = not set(word) & set("<>")
        elif is_start and not re.match(r"\w+=", word):
            name = word.rpartition("/")[2]
            found.append(name if name in PROGRAMS else "[...]")
            is_start = False
    return ", ".join(dict.fromkeys(found)) or "[...]"


def _dockerfile(text: str) -> str:
    """Which image, folders and programs it uses. Nothing else of a command, and no values."""
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    shown = []
    waiting: list[str] = []
    for line in re.sub(r"\\[ \t]*\n", " ", text).splitlines():
        if waiting:
            # The text of a file or script inside the Dockerfile.
            if line.strip() == waiting[0]:
                del waiting[0]
            continue
        waiting = _HEREDOC.findall(line)
        if instruction := _instruction(line):
            shown.append(instruction)
    return clean("\n".join(shown))


def _instruction(line: str) -> str:
    """What is shown of one instruction, or nothing if it isn't one that Tuxly knows."""
    name, _, rest = line.strip().partition(" ")
    name, rest = name.upper(), rest.strip()
    if name == "ONBUILD":
        inner = _instruction(rest)
        return f"{name} {inner}" if inner else ""
    if name in ("ENV", "ARG", "LABEL"):
        return _names_only(f"{name} {rest}")
    if name in _COMMANDS_IN_DOCKERFILES:
        rest = re.sub(r"^(?:--[a-z-]+=\S+\s+)+", "", rest)
        if name == "HEALTHCHECK":
            rest = re.sub(r"^CMD\s+", "", rest)
        if rest.startswith("["):
            # ["program", "argument"]
            try:
                rest = shlex.join([str(json.loads(rest)[0])])
            except (ValueError, LookupError, RecursionError):
                rest = ""
        return f"{name} {_programs(rest)}"
    return f"{name} {rest}" if name in _SHOWN_IN_DOCKERFILES else ""


def _names_only(line: str) -> str:
    instruction = line.split()[0]
    try:
        words = shlex.split(line)[1:]
    except ValueError:
        return f"{instruction} {HIDDEN}"
    if len(words) > 1 and "=" not in words[0]:
        # The old form, ENV NAME value.
        words = [f"{words[0]}={' '.join(words[1:])}"]
    shown = []
    for word in words:
        name, equals, value = word.partition("=")
        if not re.fullmatch(r"[A-Za-z_][\w.-]{0,80}", name):
            shown.append(HIDDEN)
        elif not equals or ("VERSION" in name and re.fullmatch(r"v?[\d.]{1,20}", value)):
            shown.append(word)
        else:
            shown.append(f"{name}={HIDDEN}")
    return " ".join([instruction, *shown])


@dataclass(frozen=True)
class Manifest:
    """`project` is what such a file means, or empty if it says nothing by itself."""

    project: str
    show: Callable[[str], str]


_NPM_FIELDS = (
    "name", "version", "private", "type", "engines", "packageManager", "workspaces", "scripts",
    "dependencies", "devDependencies", "peerDependencies", "optionalDependencies",
)  # fmt: skip
_CARGO_PACKAGE = {"name": True, "version": True, "edition": True, "rust-version": True}
_POETRY = {"dependencies": True, "group": True}

MANIFESTS = {
    "pyproject.toml": Manifest(
        "Python",
        _data(
            tomllib.loads,
            {
                # Not the authors, because their addresses don't help.
                "project": {
                    "name": True,
                    "version": True,
                    "requires-python": True,
                    "dependencies": True,
                    "optional-dependencies": True,
                    "scripts": True,
                },
                "build-system": True,
                "dependency-groups": True,
                "tool": {"poetry": _POETRY},
            },
        ),
    ),
    "requirements.txt": Manifest("Python", _requirements),
    "requirements-dev.txt": Manifest("Python", _requirements),
    "dev-requirements.txt": Manifest("Python", _requirements),
    "Pipfile": Manifest(
        "Python",
        _data(tomllib.loads, {"requires": True, "packages": True, "dev-packages": True}),
    ),
    ".python-version": Manifest("", _version),
    "package.json": Manifest("Node.js", _data(_npm, dict.fromkeys(_NPM_FIELDS, True))),
    ".nvmrc": Manifest("", _version),
    ".node-version": Manifest("", _version),
    "Cargo.toml": Manifest(
        "Rust",
        _data(
            tomllib.loads,
            {
                "package": _CARGO_PACKAGE,
                "workspace": {"members": True},
                "dependencies": True,
                "dev-dependencies": True,
                "build-dependencies": True,
            },
        ),
    ),
    "composer.json": Manifest(
        "PHP", _data(json.loads, {"name": True, "require": True, "require-dev": True})
    ),
    "Dockerfile": Manifest("container image", _dockerfile),
    "Containerfile": Manifest("container image", _dockerfile),
}
