"""Runs Tuxly's real read-only commands on a real distribution, inside a container.

Not part of an ordinary `pytest` run. `scripts/distro-tests.sh` prepares a container and starts it.
"""

import importlib.util
import os
import platform
import subprocess
from pathlib import Path

import pytest
from expectations import NOT_INSTALLED, Ran, problem, why_expected

SWITCH = "TUXLY_DISTRO_TESTS"
# Settings, programs and the package managers' own records. Nothing else in /var, because the
# services that scripts/distro-tests.sh starts write there by themselves.
WATCHED = (
    "/boot",
    "/etc",
    "/opt",
    "/usr",
    "/var/lib/apt",
    "/var/lib/dnf",
    "/var/lib/dpkg",
    "/var/lib/flatpak",
    "/var/lib/rpm",
    "/var/lib/systemd",
)
PACKAGE_LISTS = {
    "fedora": ["rpm", "-qa", "--qf", r"%{NAME}-%{EVR}.%{ARCH} %{INSTALLTIME}\n"],
    "ubuntu": ["dpkg-query", "-W", "-f", r"${Package}:${Architecture} ${Version} ${Status}\n"],
}

# Taken before any test replaces it.
real_run = subprocess.run
summary: list[Ran] = []


def pytest_configure(config):
    if os.environ.get(SWITCH) != "1":
        pytest.exit(
            f"These tests are for a prepared container. Start them with scripts/distro-tests.sh, "
            f"which sets {SWITCH}=1.",
            returncode=4,
        )
    if os.geteuid() == 0:
        pytest.exit("Run these tests as an ordinary user, like Tuxly itself.", returncode=4)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """A skipped check looks like a passed one, so here it is a failure."""
    report = yield
    if report.skipped:
        report.outcome = "failed"
        report.longrepr = f"{item.nodeid} was skipped, and nothing here may be."
    return report


def pytest_terminal_summary(terminalreporter):
    """Show what really ran, so that a green job can be checked at a glance."""
    write = terminalreporter.write_line
    release = platform.freedesktop_os_release()
    distribution = release["ID"]
    terminalreporter.section(f"commands that really ran on {release['PRETTY_NAME']}")
    for name in sorted({ran.argv[0] for ran in summary}):
        runs = [ran for ran in summary if ran.argv[0] == name]
        worked = [ran for ran in runs if ran.code == 0]
        reasons = {why_expected(ran, distribution) or "PROBLEM" for ran in runs if ran.code != 0}
        note = f", {len(runs) - len(worked)} did not: {'; '.join(sorted(reasons))}"
        write(f"{name}: {len(worked)} worked{note if reasons else ''}")


@pytest.fixture(scope="session")
def all_that_ran() -> list[Ran]:
    """What the tests before this one ran, apart from what they broke on purpose."""
    return summary


@pytest.fixture(scope="session")
def distribution() -> str:
    name = platform.freedesktop_os_release()["ID"]
    assert name in PACKAGE_LISTS, f"There are no expectations for {name} yet."
    return name


def _state(distribution: str) -> dict[str, str]:
    """Every installed package, and the size and time of every file that belongs to the system."""
    listed = real_run(PACKAGE_LISTS[distribution], capture_output=True, text=True, check=True)
    state = {f"package {line}": "installed" for line in listed.stdout.splitlines()}
    assert len(state) > 100, "The list of packages can't be right."
    for top in WATCHED:
        for folder, _, names in os.walk(top):
            for path in (Path(folder), *(Path(folder, name) for name in names)):
                try:
                    info = path.lstat()
                except OSError:
                    continue
                state[str(path)] = f"{info.st_size} bytes, changed at {info.st_ctime_ns}"
    return state


@pytest.fixture(scope="session")
def system_state(distribution):
    return lambda: _state(distribution)


@pytest.fixture(scope="session", autouse=True)
def state_before(system_state):
    return system_state()


@pytest.fixture(autouse=True)
def own_folders(tmp_path, monkeypatch):
    """An empty home folder and memory for each test."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return home


@pytest.fixture
def helper(own_folders):
    """The program that makes changes as root. Here it is only a module, without any rights."""
    source = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
    spec = importlib.util.spec_from_file_location("tuxly_helper", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # It is root's own folder, which this user can't open, and dnf needs one.
    module.ENVIRONMENT["HOME"] = str(own_folders)
    return module


class Recorder:
    """Stands in for subprocess.run. It runs the real command, and remembers how that went."""

    def __init__(self):
        self.ran: list[Ran] = []

    def __call__(self, argv, **kwargs):
        try:
            done = real_run(argv, **kwargs)
        except FileNotFoundError:
            self.ran.append(Ran(tuple(argv), None, NOT_INSTALLED))
            raise
        except subprocess.TimeoutExpired as error:
            self.ran.append(Ran(tuple(argv), None, f"it was stopped after {error.timeout} seconds"))
            raise
        output = f"{done.stdout or ''}\n{done.stderr or ''}".strip()
        self.ran.append(Ran(tuple(argv), done.returncode, output))
        return done


@pytest.fixture
def recorder(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(subprocess, "run", recorder)
    return recorder


@pytest.fixture
def ran(recorder, distribution):
    """The commands that a test ran. Afterwards, every one of them must have worked."""
    yield recorder.ran
    summary.extend(recorder.ran)
    assert recorder.ran, "This test ran no command at all."
    problems = [text for ran in recorder.ran if (text := problem(ran, distribution))]
    assert not problems, "\n\n".join(problems)
