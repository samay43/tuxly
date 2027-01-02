"""Lets Tuxly update and remove Flatpaks for real, from a tiny repository that it makes itself.

`scripts/distro-tests.sh maintenance` starts this as root, in a system that is thrown away. The
apps have a file or two and never run. Nothing is downloaded.
"""

import os
import platform
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from tuxly_brain.tools import cleanup, updates

RUNTIME = "org.tuxly.Used.Platform"
UNUSED = "org.tuxly.Unused.Platform"
APP, OLD, NEW = "org.tuxly.App", "org.tuxly.Old", "org.tuxly.New"
REMOTE = "tuxly-test"


def flatpak(*argv: str) -> str:
    done = subprocess.run(["flatpak", *argv], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        sys.exit(f"flatpak {argv} exited with code {done.returncode}:\n{done.stdout}{done.stderr}")
    return done.stdout


def publish(folder: Path, name: str, text: str, more: str = "", *options: str) -> None:
    """Put a version of a made-up app or runtime into the repository."""
    is_app = not name.endswith(".Platform")
    ref = f"{RUNTIME}/{platform.machine()}/1"
    tree = Path(tempfile.mkdtemp(dir=folder))
    if is_app:
        kind = f"[Application]\nname={name}\nruntime={ref}\nsdk={ref}\ncommand=x\n{more}"
    else:
        kind = f"[Runtime]\nname={name}\n"
    (tree / "metadata").write_text(kind)
    for part in ("files", "export") if is_app else ("usr", "files"):
        (tree / part).mkdir()
        (tree / part / "text").write_text(text * 1000)
    if is_app:
        (tree / "export/text").unlink()
    else:
        options = ("--runtime", *options)
    branch = "stable" if is_app else "1"
    flatpak("build-export", *options, str(folder / "repo"), str(tree), branch)
    flatpak("build-update-repo", str(folder / "repo"))


def use_them(scope: str, folder: Path, say: Callable[[str], None] = print) -> None:
    for name in (RUNTIME, UNUSED, APP, OLD, NEW):
        publish(folder, name, "one")
    flatpak("remote-add", scope, "--no-gpg-verify", REMOTE, f"file://{folder}/repo")
    flatpak("install", scope, "--noninteractive", REMOTE, RUNTIME, UNUSED, APP, OLD)
    before = updates.installed_refs(scope)
    assert len(before) == 4, before
    assert updates.flatpak_updates() == []

    # The end of the second one has a text with line breaks, as some on Flathub.
    publish(folder, APP, "two", "\n[Context]\nshared=network;\n")
    end = ("--end-of-life=It has\n\na new name.", f"--end-of-life-rebase={NEW}")
    publish(folder, OLD, "two", "", *end)
    [app, old] = [next(ref for ref in before if ref.startswith(f"{name}/")) for name in (APP, OLD)]
    change = updates.update_flatpaks("A test.")
    assert change.command == f"flatpak update {scope} --noninteractive {app}", change.command
    assert f"{APP} wants NEW PERMISSIONS: Context: shared=network" in change.details, change.details
    assert f"NOT updated here: {old}." in change.details and f"install {NEW}/" in change.details
    result = change.make()
    now = updates.installed_refs(scope)
    assert now.keys() == before.keys() and [ref for ref in now if now[ref] != before[ref]] == [app]
    say(f"Flatpak updates: {APP} was updated, {OLD} was left alone. {result}")

    # What would have happened without leaving it out.
    flatpak("update", scope, "--noninteractive", old)
    names = {ref.split("/")[0] for ref in updates.installed_refs(scope)}
    assert NEW in names and OLD not in names, names
    say(f"Flatpak itself replaces {OLD} by {NEW}.")

    # Flatpak pins what somebody installs by its name, so this one has to stay until then.
    assert cleanup.unused_runtimes() == []
    unused = next(ref for ref in before if ref.startswith(f"{UNUSED}/"))
    flatpak("pin", scope, "--remove", f"runtime/{unused}")
    change = cleanup.remove_runtimes("A test.")
    assert UNUSED in change.command and RUNTIME not in change.command, change.command
    result = change.make()
    names = {ref.split("/")[0] for ref in updates.installed_refs(scope)}
    assert names == {RUNTIME, APP, NEW}, names
    say(f"Flatpak runtimes: {UNUSED} was removed. {result}")


def main() -> None:
    if os.geteuid() != 0 or os.environ.get("TUXLY_DISTRO_TESTS") != "1":
        sys.exit(
            "Only for the container of scripts/distro-tests.sh, because it changes the system."
        )
    # Tuxly itself runs nothing as root. Here there is no service that would ask for a password.
    os.geteuid = lambda: 1000
    with tempfile.TemporaryDirectory() as folder:
        # Flatpak runs these after a change, in a sandbox that a container doesn't allow.
        (Path(folder) / "triggers").mkdir()
        os.environ["FLATPAK_TRIGGERSDIR"] = f"{folder}/triggers"
        use_them("--system", Path(folder))


if __name__ == "__main__":
    main()
