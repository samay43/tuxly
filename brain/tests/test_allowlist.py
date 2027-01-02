"""Every command that Tuxly runs as the user has to be in allowlist.yaml."""

import re
import shlex
from importlib.resources import files
from pathlib import Path

import pytest
import yaml

import tuxly_brain
from tuxly_brain.tools.allowlist import is_listed
from tuxly_brain.tools.changing import commands_change
from tuxly_brain.tools.runner import run_command

LIST = yaml.safe_load(files("tuxly_brain.tools").joinpath("allowlist.yaml").read_text())["tools"]

# A good value for each placeholder.
EXAMPLES = {
    "number": "5",
    "uuid": "0a1b2c3d-1111-4222-8333-444455556666",
    "path": "/var/cache",
    "scan_folder": "{home}",
    "new_folder": "{home}/Projects/tuxly",
    "environment": "{home}/app/.venv",
    "user_prefix": "{home}/.local",
    "clone_address": "https://github.com/samay43/tuxly.git",
    "display_setting": "--primary",
    "sound_service": "pipewire.service",
    "search_word": "gimp",
    "search_pattern": r"c\+\+",
    "installed_package": "kernel-core-7.4.0~rc1-1.fc45.x86_64",
    "package_version": "libc6:i386=2.43-2ubuntu1.1",
    "pip_package": "uvicorn[standard]==0.40",
    "npm_package": "@angular/cli@20",
    "cargo_package": "ripgrep@15.0.0",
    "remote": "flathub",
    "flatpak_ref": "org.gnome.Platform/x86_64/50",
    "flatpak_scope": "--user",
    "bluetooth_address": "AA:BB:CC:00:11:22",
    "interface": "wlan0",
    "unit": "cups.service",
    "unit_state": "failed",
    "lines": "50",
    "package": "g++",
    "app_id": "org.gimp.GIMP",
}


@pytest.mark.parametrize("line", LIST["commands"])
def test_every_command_is_allowed_only_as_it_is_written(line, home):
    def argv(**values):
        fill = {**EXAMPLES, **values}
        words = shlex.split(line.removesuffix("..."))
        return [
            re.sub(r"<(\w+)>", lambda found: fill[found[1]].format(home=home), word)
            for word in words
        ]

    assert is_listed(argv())
    assert is_listed([*argv(), argv()[-1]]) is line.endswith("...")
    for index in range(len(argv())):
        assert not is_listed([*argv()[:index], "--evil", *argv()[index + 1 :]])
        assert not is_listed([*argv()[:index], "--evil", *argv()[index:]])
    assert not is_listed([*argv(), "--evil"])
    for name in re.findall(r"<(\w+)>", line):
        for bad in ("", "-x", "--evil", "a b", "a;b", "$(a)", "../x", "a\n"):
            assert not is_listed(argv(**{name: bad})), (name, bad)


@pytest.mark.parametrize(
    "line",
    [
        # Programs
        "rm -rf {home}/old",
        "sh -c uptime",
        "sudo uptime",
        "/usr/bin/uptime",
        "{home}/bin/uptime",
        # Options and other words
        "systemctl restart cups.service",
        "systemctl --user restart cups.service",
        "journalctl --follow -n 100",
        "dnf list --installed",
        "dnf install vlc",
        "dnf -y install --refresh vlc",
        "dnf --assumeno install --refresh --installroot=/x vlc",
        "apt-get install vlc",
        "find -H /var -xdev -type f -size +5c -delete",
        "nmcli radio wifi off",
        "wpctl set-volume 5 900%",
        "gdctl set --persistent --layout-mode logical",
        "flatpak install --user --noninteractive other org.gimp.GIMP",
        "flatpak remote-add --user --if-not-exists flathub https://example.org/x.flatpakrepo",
        "npm install --global --prefix {home}/.local -- https://example.org/x.tgz",
        "{home}/app/.venv/bin/python -m pip install --index-url=https://example.org black",
        "/usr/bin/python3 -c print()",
        # Paths
        "find -H /etc -xdev -type f -size +5c -printf '%b\\t%D:%i\\t%p\\0'",
        "git clone -- https://github.com/samay43/tuxly.git /etc/tuxly",
        "git clone -- https://github.com/samay43/tuxly.git {home}/.ssh/tuxly",
        "git clone -- https://github.com/samay43/tuxly.git {home}/../x",
        "git clone -- https://github.com/samay43/tuxly.git {home}",
        "git clone -- file:///etc/x/y.git {home}/x",
        "/usr/bin/python3 -m venv {home}/.config/x",
        "/usr/bin/python3 -m venv {home}/x/..",
        "npm install --global --prefix /usr -- typescript",
        "/tmp/app/.venv/bin/python -m pip install black",
    ],
)
def test_nothing_else_can_run_even_after_a_yes(line, home, commands):
    argv = shlex.split(line.format(home=home))
    with pytest.raises(Exception, match="is not on Tuxly's list of commands, so it was not run"):
        commands_change([argv], "A test.", "low", "A test.").make()
    assert commands.calls == []


def test_the_home_folder_can_be_a_link(tmp_path, monkeypatch):
    """Changes use the real folder then, and the tools that read sizes the link."""
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    monkeypatch.setenv("HOME", str(tmp_path / "link"))
    for home in ("real", "link"):
        assert is_listed(["/usr/bin/python3", "-m", "venv", f"{tmp_path}/{home}/venvs/x"])
    assert not is_listed(["/usr/bin/python3", "-m", "venv", f"{tmp_path}/other/venvs/x"])


def test_nothing_runs_as_root(commands, monkeypatch):
    monkeypatch.setattr("tuxly_brain.tools.runner.os.geteuid", lambda: 0)
    assert "as root, so `uptime` was not run" in run_command(["uptime"]).note
    assert commands.calls == []


def test_no_other_code_starts_programs():
    """The list only helps if nothing goes around it. The helper has its own fixed actions."""
    source = Path(tuxly_brain.__file__).parent
    starts = re.compile(r"subprocess|os\.(system|exec|spawn|popen|posix_spawn)|import pty")
    found = {path.name for path in source.rglob("*.py") if starts.search(path.read_text())}
    assert found == {"runner.py", "root_helper.py"}
