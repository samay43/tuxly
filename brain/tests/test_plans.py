"""Plans. Commands, the package manager and the system's files are all stand-ins."""

import asyncio
import hashlib
import importlib.util
import json
import re
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tuxly_brain import terminal
from tuxly_brain.backends import Backend, Done
from tuxly_brain.tools import (
    STEP_TOOLS,
    TOOLS,
    Change,
    ChangeEnded,
    ChangeTool,
    Plan,
    PlanStep,
    ToolFailed,
    ToolRefused,
    change_service,
    config_files,
    download,
    folders,
    memory_store,
    root_helper,
    system_packages,
    use_tool,
    vendor_repositories,
)
from tuxly_brain.tools.activity_log import record_change
from tuxly_brain.tools.calling import make_if_approved
from tuxly_brain.tools.root_helper import Reply

HELPER = Path(__file__).parent.parent / "helper" / "tuxly_helper.py"
GRUB = 'GRUB_TIMEOUT=5\nGRUB_CMDLINE_LINUX="rhgb quiet"\n'
SECRET = "hunter2hunter2"
DISCORD = "com.discordapp.Discord"


class System:
    """A pretend computer. It answers the commands that Tuxly runs, and can be told to misbehave."""

    def __init__(self, home):
        self.home = home
        self.programs = {"dnf", "git", "npm", "cargo", "flatpak", "systemctl", "grub2-mkconfig"}
        self.packages = {"bash", "python3"}
        self.updated = set()
        self.repositories = {"bash", "python3", "python3-pip", "vlc", "gcc"}
        self.python = {}
        self.needed_by_pip = {}
        self.apps = set()
        self.remotes = set()
        self.cargo = {}
        self.units = {"cups.service": self.unit()}
        self.venv_works = True
        self.calls = []
        self.requests = []
        # Commands that start like this fail. Those in `ignored` claim to work, but do nothing.
        self.failing = []
        self.ignored = []

    @staticmethod
    def unit(active="inactive", enabled="disabled", load="loaded", kind="simple", run="1"):
        return {
            "LoadState": load,
            "ActiveState": active,
            "UnitFileState": enabled,
            "Type": kind,
            "Result": "success",
            "InvocationID": run,
        }

    def __call__(self, argv, **options):
        self.calls.append(argv)
        line = " ".join(argv)
        for part in self.failing:
            if part in line:
                return subprocess.CompletedProcess(argv, 1, "", f"broken, password={SECRET}")
        if any(part in line for part in self.ignored):
            return subprocess.CompletedProcess(argv, 0, "fine", "")
        code, output = self.answer(argv)
        return subprocess.CompletedProcess(argv, code, output, "")

    def answer(self, argv):
        match argv:
            case ["dnf", "--assumeno", operation, *names]:
                names = [name for name in names if name != "--refresh"]
                known = self.repositories if operation == "install" else self.packages
                if set(names) - known:
                    return 1, f"No match for argument: {' '.join(names)}"
                if operation == "install" and set(names) <= self.packages:
                    return 0, "Nothing to do."
                title = "Installing:" if operation == "install" else "Removing:"
                lines = "\n".join(f" {name} x86_64 0:1-1.fc45 fedora 1 MiB" for name in names)
                table = f"Package Arch Version\n{title}\n{lines}"
                return 1, f"{table}\n\nTransaction Summary:\n Installing: 1"
            case ["rpm", "-qa", *_]:
                versions = {name: 2 if name in self.updated else 1 for name in self.packages}
                return 0, "\n".join(f"{name} 0:{v}-1.fc45.x86_64" for name, v in versions.items())
            case ["rpm", "-qf", *_]:
                return 0, "kernel-core 0:7.3.8-300.fc45.x86_64"
            case ["rpm", "-q", *_, name]:
                return int(name not in self.packages), name
            case ["/usr/bin/python3", "-c", "import ensurepip, venv"]:
                return int(not self.venv_works), ""
            case ["/usr/bin/python3", "-m", "venv", folder]:
                (Path(folder) / "bin").mkdir(parents=True)
                (Path(folder) / "bin" / "python").touch()
                return 0, ""
            case [python, "-m", "pip", "install", *names] if python.startswith(str(self.home)):
                self.python |= {name.partition("==")[0]: "1.0" for name in names}
                self.python |= self.needed_by_pip
                return 0, "Successfully installed"
            case [python, "-B", "-c", _]:
                return 0, json.dumps([str(Path(python).parent.parent), self.python])
            case ["npm", "install", *_, name]:
                folder = self.home / ".local/lib/node_modules" / name.partition("@")[0]
                folder.mkdir(parents=True)
                (folder / "package.json").write_text('{"version": "5.1.0"}')
                return 0, ""
            case ["cargo", "install", "--list"]:
                return 0, "\n".join(f"{n} v{v}:\n    {n}" for n, v in self.cargo.items())
            case ["cargo", "install", *_, name]:
                self.cargo[name] = "1.0.0"
                return 0, ""
            case ["git", "clone", "--", address, folder]:
                (Path(folder) / ".git").mkdir(parents=True)
                (Path(folder) / ".git" / "origin").write_text(address)
                return 0, ""
            case ["git", "--git-dir", folder, "config", *_]:
                return 0, (Path(folder) / "origin").read_text()
            case ["git", "--git-dir", *_]:
                return 0, "abc"
            case ["flatpak", "remotes", "--user", "--columns=name"]:
                return 0, "\n".join(self.remotes)
            case ["flatpak", "remotes", *_]:
                return 0, "".join(f"{r}\thttps://dl.flathub.org/repo/\n" for r in self.remotes)
            case ["flatpak", "remote-add", *_]:
                self.remotes.add("flathub")
                return 0, ""
            case ["flatpak", "info", "--user", app]:
                return int(app not in self.apps), ""
            case ["flatpak", "list", *_]:
                return 0, "\n".join(self.apps)
            case ["flatpak", "install", *_, app]:
                self.apps.add(app)
                return 0, ""
            case ["systemctl", "--no-pager", "show", _, unit]:
                state = self.units.get(unit, self.unit(load="not-found", enabled=""))
                return 0, "\n".join(f"{name}={value}" for name, value in state.items())
        raise FileNotFoundError(argv[0])

    def helper(self, action, **fields):
        """What the root helper would do."""
        self.requests.append({"action": action, **fields})
        if action in self.failing:
            raise ToolFailed(f"The change failed. password={SECRET}")
        if action not in self.ignored:
            match action:
                case "install_packages":
                    self.packages |= set(fields["packages"])
                case "remove_packages":
                    self.packages -= set(fields["packages"])
                case "change_service":
                    self.change_service(fields["operation"], fields["service"])
        return Reply("done")

    def change_service(self, operation, service):
        state = self.units[service]
        if operation in ("start", "restart"):
            state |= {"ActiveState": "active", "InvocationID": state["InvocationID"] + "1"}
        elif operation == "stop":
            state["ActiveState"] = "inactive"
        else:
            state["UnitFileState"] = f"{operation}d"


@pytest.fixture
def system(monkeypatch, home):
    fake = System(home)
    monkeypatch.setattr("tuxly_brain.tools.runner.subprocess.run", fake)
    monkeypatch.setattr(
        "shutil.which", lambda name, path=None: f"/usr/bin/{name}" * (name in fake.programs) or None
    )
    for module in (change_service, config_files, system_packages, vendor_repositories):
        monkeypatch.setattr(module, "ask_helper", fake.helper)
    monkeypatch.setattr(change_service, "SETTLE_SECONDS", 0)
    return fake


class User:
    """Answers like a person who says no to the changes in `refuse`, and yes to the rest."""

    def __init__(self, *refuse, before=None):
        self.refuse = refuse
        self.before = before
        self.shown = []
        self.reported = []

    async def approve(self, shown):
        self.shown.append(shown)
        if self.before is not None:
            self.before(shown)
        text = "the plan" if isinstance(shown, Plan) else shown.command
        return not any(word in text for word in self.refuse)

    async def report(self, event):
        self.reported.append(event)

    @property
    def progress(self):
        return [(e.number, e.status) for e in self.reported if isinstance(e, PlanStep)]


def step(tool, /, **arguments):
    return {"tool": tool, "arguments": {"reason": "You asked for it.", **arguments}}


def carry_out(*steps, user=None, goal="Set up a computer"):
    user = user or User()
    arguments = {"goal": goal, "steps": list(steps)}
    return asyncio.run(use_tool("run_plan", arguments, user.approve, user.report)), user


FOLDER = step("create_folder", path="~/dev")
ENVIRONMENT = step(
    "developer_packages", manager="pip", packages=["black"], environment="~/dev/.venv"
)
PIP = step("system_packages", operation="install", packages=["python3-pip"])
ALIAS = step("edit_config_file", path="~/.bashrc", new_text="alias dev='cd ~/dev'")
LAST = step("create_folder", path="~/last")


# The two examples from the issue


def test_a_python_development_environment(system, home):
    result, user = carry_out(PIP, FOLDER, ENVIRONMENT, ALIAS, goal="Set up Python development")
    assert not result.is_error, result.text
    assert "All 4 steps were done and checked." in result.text

    # The whole plan first, then every change by itself.
    plan, *changes = user.shown
    assert isinstance(plan, Plan) and all(isinstance(change, Change) for change in changes)
    assert [change.command for change in changes] == [planned.command for planned in plan.steps]
    assert [planned.risk for planned in plan.steps] == ["low", "low", "medium", "medium"]
    assert all(planned.undo and planned.expected for planned in plan.steps)
    assert user.progress == [(n, status) for n in (1, 2, 3, 4) for status in ("running", "done")]

    assert "python3-pip" in system.packages
    assert (home / "dev/.venv/bin/python").exists()
    assert system.python == {"black": "1.0"}

    # The edit has its own note too, saved as soon as the file was written.
    assert len(memory_store.load_notes()) == 2
    [note] = memory_store.load_notes("Plan")
    assert note.task == "Plan, in the model's words: Set up Python development"
    assert note.result.startswith("All steps were done.")
    for undo in (
        "sudo dnf remove python3-pip",
        "delete the folder ~/dev with",
        "~/dev/.venv",
        ".bashrc",
    ):
        assert undo in note.result and undo in result.text


@pytest.fixture
def grub(system, monkeypatch, tmp_path):
    """The root helper's own code, which writes to a temporary folder in place of /etc."""
    spec = importlib.util.spec_from_file_location("tuxly_helper", HELPER)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    file = tmp_path / "etc" / "grub"
    file.parent.mkdir()
    file.write_text(GRUB)
    events = []

    def run(argv, timeout=0):
        events.append(argv[0])
        if argv[0] in system.failing:
            raise helper.Failed(f"{argv[0]} exited with code 1.")
        return "done"

    def ask_helper(action, **fields):
        events.append(action)
        request = {"version": root_helper.VERSION, "action": action, **fields}
        try:
            reply = helper.handle(json.dumps(request))
        except (helper.Failed, helper.Refused) as error:
            raise ToolFailed(str(error)) from None
        return Reply(reply["message"], reply.get("backup"), reply.get("undo"))

    [check] = [check for name, check in helper.FILES if name.pattern == "/etc/default/grub"]
    monkeypatch.setattr(helper, "FILES", [(re.compile(re.escape(str(file))), check)])
    monkeypatch.setattr(helper, "BACKUPS", tmp_path / "root-backups")
    monkeypatch.setattr(helper, "run", run)
    monkeypatch.setattr(helper, "log", lambda message: None)
    monkeypatch.setattr(helper, "find_program", lambda name: name in system.programs)
    monkeypatch.setattr(config_files, "GRUB", str(file))
    monkeypatch.setattr(
        config_files, "ROOT_FILES", {re.escape(str(file)): ("high", "It can stop the computer.")}
    )
    monkeypatch.setattr(config_files, "ask_helper", ask_helper)
    real_back_up = config_files._back_up

    def back_up(*arguments):
        events.append("backup")
        return real_back_up(*arguments)

    monkeypatch.setattr(config_files, "_back_up", back_up)
    return SimpleNamespace(file=file, events=events, root_backups=tmp_path / "root-backups")


def grub_edit(grub, old="GRUB_TIMEOUT=5", new="GRUB_TIMEOUT=1"):
    return step("edit_config_file", path=str(grub.file), old_text=old, new_text=new)


def test_a_boot_menu_change_with_a_backup_first(grub):
    result, user = carry_out(
        grub_edit(grub), grub_edit(grub, '"rhgb quiet"', '"quiet"'), goal="Shorter boot menu"
    )
    assert not result.is_error, result.text
    assert grub.file.read_text() == 'GRUB_TIMEOUT=1\nGRUB_CMDLINE_LINUX="quiet"\n'
    assert grub.events == ["backup", "write_file", "rebuild_boot_menu", "grub2-mkconfig"] * 2

    for planned in user.shown[0].steps:
        assert planned.backup_first and planned.risk == "high" and planned.needs_root
        assert "/var/backups/tuxly" in planned.undo and "rebuild the boot menu" in planned.undo
        # Only the helper can say whether the menu was rebuilt.
        assert "rebuil" not in planned.expected and "boot menu" in planned.unchecked
    assert "Not checked: the boot menu itself." in result.text
    note = memory_store.load_notes("Plan")[0]
    # Root runs this file as a script, so what is put back comes from the folder of root.
    assert note.backup.startswith(str(grub.root_backups))
    assert str(config_files.backups_folder()) not in note.result
    assert Path(note.backup).read_text() == GRUB
    undo = f"sudo cp {note.backup} {grub.file} && sudo grub2-mkconfig -o /boot/grub2/grub.cfg"
    assert undo in note.result and undo in result.text


def test_an_edit_while_the_password_window_is_open_stays_the_users(grub, monkeypatch):
    real = config_files.ask_helper

    def ask_helper(action, **fields):
        grub.file.write_text("GRUB_TIMEOUT=30\n")
        return real(action, **fields)

    monkeypatch.setattr(config_files, "ask_helper", ask_helper)
    result, _ = carry_out(grub_edit(grub), LAST)
    assert "Failed, and changed nothing that Tuxly can see" in result.text
    assert "To undo" not in result.text
    assert memory_store.load_notes() == []


def test_a_boot_menu_that_is_not_rebuilt_is_only_half_done(grub, system):
    system.failing.append("grub2-mkconfig")
    result, user = carry_out(grub_edit(grub), LAST)
    assert result.is_error
    assert user.progress == [(1, "running"), (1, "failed")]
    assert "Failed, but a part of it may be done" in result.text
    assert "boot menu was not rebuilt" in result.text
    note = memory_store.load_notes("Plan")[0]
    assert "a part of it may be done" in note.result
    assert f"sudo cp {note.backup} {grub.file} && sudo grub2-mkconfig" in note.result
    assert Path(note.backup).read_text() == GRUB
    assert "0 of 2 steps done" in note.result


def test_without_a_backup_the_boot_file_is_not_touched(grub, monkeypatch, system):
    def full_disk(*arguments):
        raise ToolFailed("the disk is full")

    monkeypatch.setattr(config_files, "_back_up", full_disk)
    result, _ = carry_out(grub_edit(grub), LAST)
    assert result.is_error and "the disk is full" in result.text
    assert grub.file.read_text() == GRUB
    assert grub.events == []
    assert memory_store.load_notes() == []


def test_a_wrong_backup_does_not_count(grub, monkeypatch):
    monkeypatch.setattr(config_files.shutil, "copy2", lambda old, new: Path(new).write_text("half"))
    result, _ = carry_out(grub_edit(grub), LAST)
    assert result.is_error
    assert grub.file.read_text() == GRUB
    assert grub.events == ["backup"]


def test_what_can_not_be_backed_up_can_not_be_planned(system, monkeypatch):
    """Removing what the system depends on."""
    system.packages |= {"grub2-common", "kernel-core", "vlc"}
    important = """
        kernel-core kernel-rt-core kernel-uki-virt linux-signed-image-generic linux-base
        grub2-common shim-x64 systemd-boot initramfs-tools dracut-config-rescue glibc libc6
        bash coreutils util-linux udev systemd-udev lvm2 cryptsetup cryptsetup-initramfs
        btrfs-progs dbus-broker device-mapper-multipath multipath-tools multipath-tools-boot
    """.split()
    system.packages |= set(important)
    with pytest.raises(ToolRefused, match="kernel that is needed"):
        system_packages.system_packages("remove", ["kernel-core"], "x")
    # The rest is about what would happen without that.
    monkeypatch.setattr(system_packages, "guard_kernels", lambda *a: None)
    for package in important:
        change = system_packages.system_packages("remove", [package], "x")
        assert change.risk == "high", package
        remove = step("system_packages", operation="remove", packages=[package])
        result, user = carry_out(remove, LAST)
        assert result.is_error and "backup" in result.text
        assert user.shown == []
    # An installation can remove something too.
    plan = system_packages.Preview("a table", [system_packages.Removed("old-player", "")], [])
    monkeypatch.setattr(system_packages, "preview", lambda *a: plan)
    result, user = carry_out(PIP, LAST)
    assert result.is_error and "backup" in result.text
    assert user.shown == []


def test_ordinary_packages_can_be_removed_in_a_plan(system, home):
    for package in ("vlc", "kernel-devel", "glibc-devel", "libudev-dev", "systemd-container",
                    "systemd-import-keys", "device-mapper-multipath-libs"):  # fmt: skip
        system.packages.add(package)
        assert system_packages.system_packages("remove", [package], "x").risk == "medium"
        result, _ = carry_out(step("system_packages", operation="remove", packages=[package]), LAST)
        assert "1. Done and checked" in result.text
        (home / "last").rmdir()


def test_a_new_boot_file_can_not_be_planned(grub):
    grub.file.unlink()
    result, user = carry_out(
        step("edit_config_file", path=str(grub.file), new_text="GRUB_A=1"), FOLDER
    )
    assert result.is_error and "backup" in result.text
    assert user.shown == []


# Stopping


def test_a_failed_step_stops_the_plan(system, home):
    system.failing.append("pip install")
    result, user = carry_out(FOLDER, ENVIRONMENT, LAST)
    assert result.is_error
    assert user.progress == [(1, "running"), (1, "done"), (2, "running"), (2, "failed")]
    assert len(user.shown) == 3
    assert not (home / "last").exists()
    assert "stopped at step 2 of 3" in result.text
    assert "3. Not started: create the folder ~/last" in result.text
    # The environment itself was made before pip failed.
    assert "a part of it may be done" in result.text
    [note] = memory_store.load_notes()
    assert "1 of 3 steps done" in note.result
    assert "(3) Not started" in note.result
    for text in (result.text, note.result):
        assert SECRET not in text


@pytest.mark.parametrize("refused", ["the plan", "mkdir", "venv", "last"])
def test_after_a_no_nothing_else_is_done(system, home, refused):
    result, user = carry_out(FOLDER, ENVIRONMENT, LAST, user=User(refused))
    assert result.is_error
    # A question can also expire, and that isn't the same as a no.
    assert re.search("the person said no( to the plan,)? or didn't answer in time", result.text)
    assert (home / "dev").exists() is (refused in ("venv", "last"))
    assert bool(system.python) is (refused == "last")
    assert not (home / "last").exists()
    assert len(user.shown) == 1 + ["the plan", "mkdir", "venv", "last"].index(refused)
    # Nothing to undo, so nothing to remember.
    assert len(memory_store.load_notes()) == (refused in ("venv", "last"))


@pytest.mark.parametrize("answer", [None, "yes", 1, [True]])
def test_only_true_starts_a_plan_or_makes_a_change(system, home, answer):
    shown = []

    async def approve(change):
        shown.append(change)
        return answer

    async def only_the_plan(change):
        shown.append(change)
        return True if isinstance(change, Plan) else answer

    for approver, asked in ((approve, 1), (only_the_plan, 2)):
        shown.clear()
        arguments = {"goal": "x", "steps": [FOLDER, LAST]}
        assert asyncio.run(use_tool("run_plan", arguments, approver)).is_error
        assert len(shown) == asked
    assert list(home.iterdir()) == []


def test_approvers_that_do_not_know_plans_change_nothing(system, home):
    async def approve(shown):
        return bool(shown.command)

    arguments = {"goal": "x", "steps": [FOLDER, LAST]}
    with pytest.raises(AttributeError):
        asyncio.run(use_tool("run_plan", arguments, approve))
    assert asyncio.run(use_tool("run_plan", arguments)).is_error
    assert list(home.iterdir()) == []


def test_things_that_change_while_a_plan_runs_are_noticed(system, home):
    def meddle(shown):
        if isinstance(shown, Plan):
            (home / "last").mkdir()

    result, user = carry_out(FOLDER, LAST, user=User(before=meddle))
    assert result.is_error and "already exists" in result.text
    assert len(user.shown) == 2
    assert "Failed, and changed nothing that Tuxly can see" in result.text


def test_a_change_that_became_riskier_says_so(system, monkeypatch):
    checks = iter([(True, "Verified."), (False, "NOT verified.")])
    monkeypatch.setattr("tuxly_brain.tools.flathub.verification", lambda app: next(checks))
    app = step("flatpak_app", operation="install", app_id=DISCORD)
    _, user = carry_out(app, LAST)
    assert (user.shown[0].steps[0].risk, user.shown[1].risk) == ("low", "medium")
    assert "NOT what the plan showed" in user.shown[1].difference


def test_other_details_than_in_the_plan_are_pointed_out(system, home):
    (home / ".bashrc").write_text("a\nb\n")

    def meddle(shown):
        if isinstance(shown, Plan):
            (home / ".bashrc").write_text("totally\ndifferent\n")

    _, user = carry_out(ALIAS, LAST, user=User(before=meddle))
    assert "not the same as in the plan" in user.shown[1].difference
    _, user = carry_out(ALIAS, step("create_folder", path="~/other"))
    assert "not the same" not in user.shown[1].difference


def stop_when(arguments, reached):
    """Carry out a plan and cancel it, as Ctrl+C does, when `reached` is set."""

    async def run():
        task = asyncio.create_task(use_tool("run_plan", arguments, User().approve))
        assert await asyncio.to_thread(reached.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    return run


def test_stopping_halfway_keeps_the_note(system, home, monkeypatch):
    reached, go_on = threading.Event(), threading.Event()
    real = system.answer

    def slow(argv):
        if "venv" in argv:
            reached.set()
            go_on.wait(5)
        return real(argv)

    monkeypatch.setattr(system, "answer", slow)
    run = stop_when({"goal": "x", "steps": [FOLDER, ENVIRONMENT, LAST]}, reached)

    async def stop():
        await run()
        [note] = memory_store.load_notes()
        go_on.set()
        return note

    note = asyncio.run(stop())
    assert "(1) Done and checked" in note.result
    assert "(2) Stopped while it was being made" in note.result
    assert "(3) Not started" in note.result
    # Only what this step makes, not the folder from the step before.
    assert "To undo it, if needed: delete the folder ~/dev/.venv" in note.result
    assert not (home / "last").exists()
    # It was finished in the background, and the note knows.
    [note] = memory_store.load_notes()
    assert "(2) Made, but not checked" in note.result
    assert system.python == {"black": "1.0"}


def test_when_nothing_can_be_compared_the_usual_undo_is_given(system, monkeypatch):
    real = system.helper

    def helper(action, **fields):
        system.failing.append("rpm -qa")
        return real(action, **fields)

    monkeypatch.setattr(system_packages, "ask_helper", helper)
    result, _ = carry_out(PIP, LAST)
    assert result.is_error
    assert "can't be listed" in result.text
    assert "To undo it, if needed: run `sudo dnf remove python3-pip`." in result.text


def test_new_parent_folders_are_part_of_the_undo(system, home):
    result, _ = carry_out(step("create_folder", path="~/a/b"), LAST)
    assert "delete the folder ~/a/b with whatever is in it by then, and ~/a if it is empty" in (
        result.text
    )


# The user's own work


def while_asked(word, action):
    """Do something as the user, while the question about this change is open."""

    def before(shown):
        if isinstance(shown, Change) and word in shown.command:
            action()

    return User(before=before)


def test_what_the_user_made_meanwhile_is_never_to_be_undone(system, home, monkeypatch):
    """Tuxly must not say that the user's own folder, repository, file or package is its work."""
    monkeypatch.setattr(download, "open_url", lambda *a: pytest.fail("not reached"))
    (home / ".bashrc").write_text("old\n")
    url = "https://github.com/a/b/tool.zip"
    clone = step("clone_repository", url="https://github.com/samay43/tuxly")
    system.failing.append("install_packages")

    def write(path, text="mine"):
        def action():
            (home / path).parent.mkdir(parents=True, exist_ok=True)
            (home / path).write_text(text)

        return action

    for change, word, action in [
        (FOLDER, "mkdir", write("dev/thesis.txt")),
        (clone, "clone", write("Projects/tuxly/work.txt")),
        (step("download_file", url=url), "download", write("Downloads/tool.zip")),
        (ALIAS, "bashrc", write(".bashrc", "my own edit\n")),
        (PIP, "dnf", lambda: system.packages.add("mypackage")),
    ]:
        result, _ = carry_out(change, LAST, user=while_asked(word, action))
        assert result.is_error
        assert "Failed, and changed nothing that Tuxly can see" in result.text, result.text
        assert "To undo" not in result.text and "nothing to undo" in result.text
        assert memory_store.load_notes() == []
    assert (home / ".bashrc").read_text() == "my own edit\n"


def test_what_was_there_before_the_change_is_never_to_be_undone(home):
    """Whatever stopped the change, and whether it noticed or not."""
    url = "https://github.com/a/b/tool.zip"
    for tool, arguments, path in [
        ("create_folder", {"path": "~/dev"}, "dev"),
        ("clone_repository", {"url": "https://github.com/a/tuxly"}, "Projects/tuxly"),
        ("download_file", {"url": url}, "Downloads/tool.zip"),
    ]:
        (home / path).mkdir(parents=True)
        assert STEP_TOOLS[tool].effect(**arguments).undo_now(None) == ""


@pytest.mark.parametrize("was_there", [False, True])
@pytest.mark.parametrize("path", ["thesis.txt", "bin/python"])
def test_no_environment_is_made_around_files_of_the_user(system, home, was_there, path):
    """Python itself would accept the folder, and undoing the step would then delete the files."""
    file = home / "dev/.venv" / path
    if was_there:
        (home / "dev/.venv").mkdir(parents=True)

    def action():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("mine")

    result, _ = carry_out(ENVIRONMENT, LAST, user=while_asked("venv", action))
    assert result.is_error and "Refused: ~/dev/.venv" in result.text
    assert "To undo" not in result.text and "nothing to undo" in result.text
    assert memory_store.load_notes() == []
    assert file.read_text() == "mine"
    assert not any("venv" in call or "pip" in call for call in system.calls)


def test_a_folder_that_was_there_is_emptied_but_not_deleted(system, home):
    (home / "dev/.venv").mkdir(parents=True)
    result, user = carry_out(ENVIRONMENT, LAST)
    assert user.shown[0].steps[0].undo == "empty the folder ~/dev/.venv"
    [note] = memory_store.load_notes()
    for text in (result.text, note.result):
        assert "To undo it: empty the folder ~/dev/.venv." in text
        assert "delete the folder ~/dev/.venv" not in text


def test_a_folder_that_appears_at_the_last_moment_stays_the_users(system, home, monkeypatch):
    real = Path.mkdir

    def mkdir(self, *arguments, **options):
        if self == home / "dev" and options.get("parents"):
            real(self)
            (self / "thesis.txt").write_text("mine")
        return real(self, *arguments, **options)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    result, _ = carry_out(FOLDER, LAST)
    assert "~/dev already exists" in result.text
    assert "To undo" not in result.text and "nothing to undo" in result.text
    assert memory_store.load_notes() == []


def test_an_edit_right_after_ours_is_not_to_be_overwritten(system, home, monkeypatch):
    (home / ".bashrc").write_text("old\n")
    real = config_files._write_own

    def write_own(file, *rest):
        backup = real(file, *rest)
        file.write_text("my own edit\n")
        return backup

    monkeypatch.setattr(config_files, "_write_own", write_own)
    result, _ = carry_out(ALIAS, LAST)
    assert "Made, but the check failed" in result.text
    assert "compare ~/.bashrc with" in result.text
    assert "To undo it: run `cp" not in result.text


def test_a_failure_before_the_change_leaves_no_note(system, home, monkeypatch):
    monkeypatch.setattr(Path, "mkdir", raise_for(home / "dev", Path.mkdir))
    result, _ = carry_out(FOLDER, LAST)
    assert result.is_error and "nothing to undo" in result.text
    assert memory_store.load_notes() == []


def raise_for(path, real):
    def mkdir(self, *arguments, **options):
        if self == path:
            raise PermissionError(13, "Permission denied")
        return real(self, *arguments, **options)

    return mkdir


def test_a_no_at_the_first_step_leaves_nothing_to_undo(system, home):
    result, _ = carry_out(FOLDER, LAST, user=User("mkdir"))
    assert "Nothing was changed, so there is nothing to undo." in result.text
    assert "To undo everything" not in result.text


# Complete undo texts


def test_a_command_to_undo_is_never_cut(system, home, monkeypatch):
    names = {f"library-with-a-long-name-{number:03}" for number in range(400)}
    system.packages |= names | {"vlc"}
    real = system.helper

    def helper(action, **fields):
        system.packages -= names
        return real(action, **fields)

    monkeypatch.setattr(system_packages, "ask_helper", helper)
    result, _ = carry_out(step("system_packages", operation="remove", packages=["vlc"]), LAST)
    [note] = memory_store.load_notes()
    command = f"`sudo dnf install {' '.join(sorted(names | {'vlc'}))}`"
    assert command in result.text and command in note.result


def test_undoing_an_installation_says_what_it_does_not_cover(system, home, monkeypatch):
    system.packages.add("git")
    system.repositories.add("git")
    real = system.helper

    def helper(action, **fields):
        system.packages.add("cpp")
        system.packages.discard("bash")
        system.updated.add("python3")
        return real(action, **fields)

    monkeypatch.setattr(system_packages, "ask_helper", helper)
    install = step("system_packages", operation="install", packages=["git", "gcc"])
    result, user = carry_out(install, LAST)
    # git was there before, so it isn't removed.
    assert "`sudo dnf remove gcc`" in user.shown[0].steps[0].undo
    assert "`sudo dnf remove gcc`" in result.text
    assert "new too, and can stay: cpp" in result.text
    # Something can also go with it that was not in the preview.
    assert "`sudo dnf install bash`" in result.text
    assert "updated, which can't be undone here: python3" in result.text


def test_undoing_pip_covers_what_the_packages_needed(system, home):
    (home / "dev/.venv/bin").mkdir(parents=True)
    (home / "dev/.venv/bin/python").touch()
    system.python = {"click": "7.0"}
    system.needed_by_pip = {"click": "8.0", "pathspec": "1.0"}
    result, user = carry_out(ENVIRONMENT, LAST)
    assert "pip uninstall black pathspec`" in result.text
    assert "pip install click==7.0`" in result.text
    assert "the same for what else" in user.shown[0].steps[0].undo


def test_undoing_something_that_was_like_that_already(system):
    system.units["sshd.service"] = system.unit(active="active", enabled="enabled")
    _, user = carry_out(service("start", "sshd"), service("enable", "sshd"))
    assert all("not needed" in planned.undo for planned in user.shown[0].steps)


# The note, and reporting


def test_the_note_is_right_at_every_moment(system, home):
    """Closing the terminal ends Tuxly at once, so the note can't wait for the end of the plan."""
    seen = []

    def look(shown):
        seen.append([note.result for note in memory_store.load_notes()])

    real = system.answer

    def while_made(argv):
        if "venv" in argv:
            look(None)
        return real(argv)

    system.answer = while_made
    carry_out(FOLDER, ENVIRONMENT, LAST, user=User(before=look))
    plan, first, second, making, third = seen
    assert plan == first == []
    assert "(1) Done and checked" in second[0] and "(2) Not started" in second[0]
    assert "(2) Stopped while it was being made" in making[0]
    assert "2 of 3 steps done" in third[0] and "(2) Done and checked" in third[0]
    assert len(memory_store.load_notes()) == 1


def test_clearing_the_memory_during_a_plan_does_no_harm(system, home):
    def clear(shown):
        if isinstance(shown, Change) and "last" in shown.command:
            memory_store.clear()
            memory_store.save_note("Another task", "Another result")

    carry_out(FOLDER, LAST, user=User(before=clear))
    plan, other = memory_store.load_notes()
    assert "All steps were done" in plan.result
    assert (other.task, other.result) == ("Another task", "Another result")


def test_a_cleared_note_never_becomes_another_one(home):
    """Not even for a plan with the same goal, which another conversation can have."""
    old = memory_store.save_note("Same goal", "first")
    memory_store.clear()
    new = memory_store.save_note("Same goal", "second")
    assert new != old
    assert not memory_store.update_note(old, "Same goal", "changed", None)
    memory_store.delete_note(old, "Same goal")
    assert [note.result for note in memory_store.load_notes()] == ["second"]


def test_notes_stay_in_order(home, monkeypatch):
    """Also with those from before, which were counted from 1, and when the clock is set back."""
    memory_store.save_note("x", "old")
    with memory_store._open() as database:
        database.execute("UPDATE notes SET id = 1")
    memory_store.save_note("x", "now")
    monkeypatch.setattr(memory_store.time, "time_ns", lambda: 0)
    memory_store.save_note("x", "clock set back")
    assert [note.result for note in memory_store.load_notes()] == ["clock set back", "now", "old"]


def test_a_crash_while_making_a_change_is_reported(system, home, monkeypatch):
    mkdir = Path.mkdir

    def crash(self, *arguments, **options):
        if self.name == "dev":
            raise RuntimeError("a bug")
        mkdir(self, *arguments, **options)

    user = User()
    change = folders.create_folder("~/dev", "x")
    monkeypatch.setattr(Path, "mkdir", crash)
    with pytest.raises(RuntimeError, match="a bug"):
        recorded = record_change("create_folder")
        asyncio.run(make_if_approved(change, recorded, user.approve, user.report))
    [event] = user.reported
    assert isinstance(event, ChangeEnded)
    assert event.change is change and event.result is None


def test_every_change_reports_how_it_ended(system, home):
    system.failing.append("pip install")
    _, user = carry_out(FOLDER, ENVIRONMENT, LAST)
    plan, *changes = user.shown
    ended = [event for event in user.reported if isinstance(event, ChangeEnded)]
    assert all(event.change is change for event, change in zip(ended, changes, strict=True))
    assert [event.result.is_error for event in ended] == [False, True]
    assert SECRET not in ended[1].result.text
    assert all(event.plan is plan for event in user.reported if isinstance(event, PlanStep))
    # What was made comes before what the check found.
    assert [type(event) for event in user.reported[:3]] == [PlanStep, ChangeEnded, PlanStep]


def test_a_single_change_reports_how_it_ended(system, home):
    user = User()
    arguments = FOLDER["arguments"]
    asyncio.run(use_tool("create_folder", arguments, user.approve, user.report))
    [event] = user.reported
    assert event.change is user.shown[0]
    assert event.result.text == "Created ~/dev."
    refusing = User("mkdir")
    arguments = LAST["arguments"]
    asyncio.run(use_tool("create_folder", arguments, refusing.approve, refusing.report))
    assert refusing.reported == []


def test_a_problem_while_reporting_changes_nothing(system, home):
    async def broken(event):
        raise OSError("the window is gone")

    arguments = {"goal": "x", "steps": [FOLDER, LAST]}
    result = asyncio.run(use_tool("run_plan", arguments, User().approve, broken))
    assert not result.is_error


def test_stopping_does_not_wait_for_the_report(system, home, monkeypatch):
    reached, go_on = threading.Event(), threading.Event()
    real = system.answer

    def slow(argv):
        if "clone" in argv:
            reached.set()
            go_on.wait(5)
        return real(argv)

    monkeypatch.setattr(system, "answer", slow)
    reported = []

    async def report(event):
        reported.append(event)
        if isinstance(event, ChangeEnded):
            await asyncio.Event().wait()

    async def stop():
        clone = step("clone_repository", url="https://github.com/samay43/tuxly")
        task = asyncio.create_task(
            use_tool("clone_repository", clone["arguments"], User().approve, report)
        )
        assert await asyncio.to_thread(reached.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        await asyncio.sleep(0)
        go_on.set()

    asyncio.run(stop())
    [event] = reported
    assert event.result is None


def test_a_crash_while_asking_keeps_the_note(system, home):
    def crash(shown):
        if isinstance(shown, Change) and "last" in shown.command:
            raise RuntimeError

    with pytest.raises(RuntimeError):
        carry_out(FOLDER, LAST, user=User(before=crash))
    [note] = memory_store.load_notes()
    assert "(1) Done and checked" in note.result and "(2) Not started" in note.result


def test_a_broken_memory_does_not_look_like_a_failed_plan(system, home, memory_folder):
    memory_folder.mkdir(parents=True)
    (memory_folder / "memory.db").write_text("this is not a database" * 100)
    result, _ = carry_out(FOLDER, LAST)
    assert not result.is_error
    assert "could not be noted" in result.text


# Checks. Each one has to notice when a change only claims to have worked.


def ignore(*parts):
    return lambda system, home, monkeypatch: system.ignored.extend(parts)


def crash_after_start(system, home, monkeypatch):
    monkeypatch.setattr(
        system,
        "change_service",
        lambda operation, service: system.units[service].update(ActiveState="activating"),
    )


def empty_repository(system, home, monkeypatch):
    system.failing.append("rev-parse")


def wrong_version(system, home, monkeypatch):
    real = system.answer
    monkeypatch.setattr(
        system,
        "answer",
        lambda argv: (
            (0, json.dumps([str(home / "dev/.venv"), {"black": "24.0"}]))
            if "-B" in argv
            else real(argv)
        ),
    )


def broken_python(system, home, monkeypatch):
    system.failing.append("-B -c")


def lost_folder(system, home, monkeypatch):
    real = Path.mkdir
    monkeypatch.setattr(
        Path, "mkdir", lambda path, *a, **o: None if path == home / "dev" else real(path, *a, **o)
    )


def other_content(system, home, monkeypatch):
    monkeypatch.setattr(
        config_files, "_write_own", lambda file, *rest: file.write_text("other") and None
    )


def service(operation, unit="cups"):
    return step("change_service", operation=operation, service=unit)


@pytest.mark.parametrize(
    ("change", "misbehave", "problem"),
    [
        (PIP, ignore("install_packages"), "not installed: python3-pip"),
        (
            step("system_packages", operation="remove", packages=["vlc"]),
            ignore("remove_packages"),
            "still installed: vlc",
        ),
        (service("start"), ignore("change_service"), "now: inactive"),
        (service("start"), crash_after_start, "now: activating"),
        (service("enable"), ignore("change_service"), "now: inactive, disabled"),
        (service("stop", "sshd"), ignore("change_service"), "now: active"),
        (service("disable", "sshd"), ignore("change_service"), "enabled"),
        (service("restart", "sshd"), ignore("change_service"), "it was not restarted"),
        (ENVIRONMENT, ignore("pip install"), "not installed: black"),
        (ENVIRONMENT, broken_python, "doesn't work"),
        (
            step(
                "developer_packages",
                manager="pip",
                packages=["black==25.1"],
                environment="~/dev/.venv",
            ),
            wrong_version,
            "version 24.0 instead of 25.1",
        ),
        (
            step("developer_packages", manager="npm", packages=["typescript"]),
            ignore("npm install"),
            "not installed: typescript",
        ),
        (
            step("developer_packages", manager="cargo", packages=["ripgrep"]),
            ignore("cargo install --locked"),
            "not installed: ripgrep",
        ),
        (
            step("clone_repository", url="https://github.com/samay43/tuxly"),
            ignore("git clone"),
            "is not a copy",
        ),
        (
            step("clone_repository", url="https://github.com/samay43/tuxly"),
            empty_repository,
            "no code in it",
        ),
        (
            step("flatpak_app", operation="install", app_id=DISCORD),
            ignore("flatpak install"),
            "not installed",
        ),
        (step("add_vendor_repository", name="vscode"), ignore(), "can't be read"),
        (FOLDER, lost_folder, "is not there"),
        (ALIAS, other_content, "doesn't have the new content"),
    ],
)
def test_checks_notice_changes_that_did_not_work(
    system, home, monkeypatch, tmp_path, change, misbehave, problem
):
    system.packages.add("vlc")
    system.units["sshd.service"] = system.unit(active="active", enabled="enabled")
    monkeypatch.setattr("tuxly_brain.tools.flathub.verification", lambda app: (True, "Verified."))
    temporary_repository(monkeypatch, tmp_path)
    (home / ".bashrc").write_text("mine\n")
    misbehave(system, home, monkeypatch)
    result, user = carry_out(change, LAST)
    assert result.is_error
    assert "Made, but the check failed" in result.text, result.text
    assert problem in result.text
    assert user.progress == [(1, "running"), (1, "unconfirmed")]
    assert not (home / "last").exists()
    [note] = memory_store.load_notes("Plan")
    assert "0 of 2 steps done" in note.result and "the check failed" in note.result


def test_a_service_that_does_one_job_has_to_show_a_new_run(system, home, monkeypatch):
    unit = system.units["fstrim.service"] = system.unit(kind="oneshot", enabled="static", run="")
    system.ignored.append("change_service")
    for operation in ("start", "restart"):
        result, user = carry_out(service(operation, "fstrim"), LAST)
        assert "Made, but the check failed" in result.text
        assert "can't confirm that fstrim.service ran" in result.text
        assert "To undo everything" not in result.text
        assert "Nothing was changed" not in result.text
        assert "not possible by stopping it" in user.shown[0].steps[0].undo

    # systemd can also have forgotten the run from before.
    unit["InvocationID"] = "old"

    def forget(action, **fields):
        unit["InvocationID"] = ""
        return Reply("done")

    monkeypatch.setattr(change_service, "ask_helper", forget)
    result, _ = carry_out(service("start", "fstrim"), LAST)
    assert "can't confirm that fstrim.service ran" in result.text

    def helper(action, **fields):
        unit["InvocationID"] = "new"
        return Reply("done")

    monkeypatch.setattr(change_service, "ask_helper", helper)
    result, _ = carry_out(service("start", "fstrim"), step("create_folder", path="~/a"))
    assert not result.is_error
    # It ran again, but failed.
    unit |= {"InvocationID": "", "Result": "exit-code"}
    result, _ = carry_out(service("start", "fstrim"), step("create_folder", path="~/b"))
    assert result.is_error and "not as expected" in result.text


def test_a_service_gets_a_moment_before_it_is_checked(system, monkeypatch):
    waited = []

    def sleep(seconds):
        waited.append(seconds)
        system.units["cups.service"]["ActiveState"] = "failed"

    monkeypatch.setattr(change_service, "SETTLE_SECONDS", 2)
    monkeypatch.setattr(change_service.time, "sleep", sleep)
    result, _ = carry_out(service("start"), LAST)
    assert result.is_error and "now: failed" in result.text
    assert waited == [2]


def test_the_python_of_an_environment_has_to_be_its_own(system, home, monkeypatch):
    real = system.answer
    monkeypatch.setattr(
        system,
        "answer",
        lambda argv: (0, json.dumps(["/usr", {"black": "1.0"}])) if "-B" in argv else real(argv),
    )
    result, _ = carry_out(ENVIRONMENT, LAST)
    assert "Made, but the check failed" in result.text
    assert "doesn't belong to ~/dev/.venv" in result.text


@pytest.mark.parametrize(("content", "key"), [("baseurl=https://example.com", "key"), (None, "")])
def test_a_vendor_repository_needs_the_right_address_and_a_key(
    system, home, monkeypatch, tmp_path, content, key
):
    url, path, key_path = temporary_repository(monkeypatch, tmp_path)

    def helper(action, **fields):
        for file, text in ((path, content or f"baseurl={url}"), (key_path, key)):
            Path(file).parent.mkdir(parents=True, exist_ok=True)
            Path(file).write_text(text)
        return Reply("done")

    monkeypatch.setattr(vendor_repositories, "ask_helper", helper)
    result, _ = carry_out(step("add_vendor_repository", name="vscode"), LAST)
    assert "Made, but the check failed" in result.text
    assert "doesn't have the expected content" in result.text


def test_a_second_edit_of_a_new_file_does_not_create_it(system, home):
    more = step("edit_config_file", path="~/.bashrc", new_text="alias b='cd ~'")
    result, _ = carry_out(ALIAS, more)
    assert "1. Done and checked: create ~/.bashrc" in result.text
    assert "2. Done and checked: change ~/.bashrc" in result.text


def test_the_backup_is_made_once(system, home):
    (home / ".bashrc").write_text("old\n")
    result, _ = carry_out(ALIAS, LAST)
    assert not result.is_error
    [folder] = config_files.backups_folder().iterdir()
    [note] = memory_store.load_notes("Plan")
    assert note.backup == str(folder / ".bashrc")


def temporary_repository(monkeypatch, tmp_path):
    entry = {**vendor_repositories.REPOSITORIES["vscode"]}
    url, path, key = entry["dnf"]
    entry["dnf"] = (url, f"{tmp_path}{path}", f"{tmp_path}{key}")
    monkeypatch.setitem(vendor_repositories.REPOSITORIES, "vscode", entry)
    return entry["dnf"]


def test_a_download_is_compared_with_what_was_received(system, home, monkeypatch):
    url = "https://github.com/a/b/tool.zip"
    saved = home / "Downloads" / "tool.zip"
    saved.parent.mkdir()
    content = [b"half"]

    def plan(url, reason):
        def make():
            saved.write_bytes(content[0])
            return f"SHA-256: {hashlib.sha256(b'whole').hexdigest()}"

        return Change("download", "Saves it.", "low", False, make, reason)

    fake = ChangeTool(**{**vars(download.TOOL), "plan": plan})
    monkeypatch.setitem(STEP_TOOLS, "download_file", fake)
    result, _ = carry_out(step("download_file", url=url), LAST)
    assert result.is_error and "not the file that was downloaded" in result.text
    saved.unlink()
    content[0] = b"whole"
    result, _ = carry_out(step("download_file", url=url), LAST)
    assert not result.is_error


def test_every_kind_of_step_can_work(system, home, monkeypatch, tmp_path):
    """Otherwise the checks above could fail for another reason."""
    monkeypatch.setattr("tuxly_brain.tools.flathub.verification", lambda app: (True, "Verified."))
    system.units["sshd.service"] = system.unit(active="active", enabled="enabled")
    url, path, key = temporary_repository(monkeypatch, tmp_path)
    helper = system.helper

    def with_repository(action, **fields):
        if action == "add_repository":
            for file, content in ((path, f"baseurl={url}"), (key, "key")):
                Path(file).parent.mkdir(parents=True, exist_ok=True)
                Path(file).write_text(content)
            system.repositories.add("code")
        return helper(action, **fields)

    for module in (vendor_repositories, system_packages):
        monkeypatch.setattr(module, "ask_helper", with_repository)
    result, user = carry_out(
        step("add_vendor_repository", name="vscode"),
        step("system_packages", operation="install", packages=["code"]),
        step("developer_packages", manager="npm", packages=["typescript@5"]),
        step("developer_packages", manager="cargo", packages=["ripgrep"]),
        step("clone_repository", url="https://github.com/samay43/tuxly"),
        step("flatpak_app", operation="install", app_id=DISCORD),
        service("start"),
        service("enable"),
    )
    assert not result.is_error, result.text
    # The package is unknown until the repository is there, and the plan says so.
    unknown = user.shown[0].steps[1]
    assert (unknown.waits_for, unknown.risk, unknown.command) == (1, None, "")
    assert "after step 1" in unknown.explanation
    assert "could not show this" in user.shown[2].difference
    for undo in (
        f"sudo rm {path} {key}",
        "sudo dnf remove code`",
        f"npm uninstall --global --prefix {home}/.local typescript",
        "cargo uninstall ripgrep",
        "~/Projects",
        "flatpak remote-delete --user flathub",
        "sudo systemctl stop cups.service",
        "sudo systemctl disable cups.service",
    ):
        assert undo in result.text

    result, _ = carry_out(service("restart", "sshd"), service("stop", "sshd"))
    assert not result.is_error
    assert "sudo systemctl start sshd.service" in result.text
    result, _ = carry_out(
        service("disable", "sshd"), step("system_packages", operation="remove", packages=["code"])
    )
    assert not result.is_error
    assert "sudo dnf install code" in result.text


def test_undoing_brings_back_the_version_from_before(system, home):
    (home / "dev/.venv/bin").mkdir(parents=True)
    (home / "dev/.venv/bin/python").touch()
    system.python = {"black": "0.9"}
    upgrade = step(
        "developer_packages",
        manager="pip",
        packages=["black", "ruff"],
        environment="~/dev/.venv",
    )
    result, user = carry_out(upgrade, LAST)
    python = home / "dev/.venv/bin/python"
    # In the plan, what was there before isn't removed either.
    usual = f"`{python} -m pip uninstall ruff` and `{python} -m pip install black==0.9`"
    assert usual in user.shown[0].steps[0].undo
    assert (
        f"`{python} -m pip uninstall ruff` and `{python} -m pip install black==0.9`" in result.text
    )
    # Nothing was different the second time.
    result, _ = carry_out(upgrade, step("create_folder", path="~/other"))
    assert "nothing to undo, because Tuxly sees no difference" in result.text


def test_an_update_in_a_plan_that_changed_nothing_is_not_done(system, monkeypatch):
    """The check of the step finds vlc. Only the tool itself knows which version was planned."""
    system.packages.add("vlc")
    incoming = [system_packages.Incoming("vlc", "0:2-1.fc45.x86_64", "updates")]
    update = system_packages.Preview("a table", [], incoming)
    monkeypatch.setattr(system_packages, "preview", lambda *a: update)
    vlc = step("system_packages", operation="install", packages=["vlc"])
    system.ignored.append("install_packages")
    result, user = carry_out(vlc, LAST)
    assert result.is_error and "Made, but the check failed" in result.text
    assert "vlc is 0:1-1.fc45.x86_64 and not 0:2-1.fc45.x86_64" in result.text
    assert "Done and checked" not in result.text
    assert (1, "unconfirmed") in user.progress and (1, "done") not in user.progress


def test_what_a_name_stands_for_is_checked_in_a_plan_too(system, monkeypatch):
    system.packages.add("vim-enhanced")
    monkeypatch.setattr(system_packages, "_names_of", lambda name: {"vim-enhanced"})
    effect = system_packages.TOOL.effect(operation="remove", packages=["vim"])
    with pytest.raises(ToolFailed, match="still installed: vim-enhanced"):
        effect.check("")
    system.packages.remove("vim-enhanced")
    effect.check("")


def test_packages_are_checked_with_apt_too(system, monkeypatch):
    system.programs = {"apt-get"}
    installed = ["bash"]
    listed = "\n".join
    real = system.answer

    def answer(argv):
        if argv[0] == "apt-get":
            source = "Ubuntu:26.04/resolute [amd64]"
            return 0, f"The following NEW packages\nInst {argv[-1]} (1.0 {source})\n"
        if argv[0] == "dpkg-query":
            return 0, listed(
                [*(f"ii \t{name}\t1.0\tall" for name in installed), "rc \tvlc\t1.0\tall"]
            )
        return real(argv)

    monkeypatch.setattr(system, "answer", answer)
    install = step("system_packages", operation="install", packages=["vlc"])
    result, _ = carry_out(install, LAST)
    # It is only on the list because of its old settings.
    assert result.is_error and "not installed: vlc" in result.text
    monkeypatch.setattr(
        system_packages, "ask_helper", lambda *a, **f: installed.append("vlc") or Reply("ok")
    )
    result, _ = carry_out(install, LAST)
    assert not result.is_error
    assert "sudo apt remove vlc" in result.text


# What a plan can be


def test_every_tool_that_really_changes_something_can_be_a_step():
    changing = {name for name, tool in TOOLS.items() if isinstance(tool, ChangeTool)}
    # Reading the health of a disk changes nothing, so a plan has no use for it.
    assert set(STEP_TOOLS) == changing - {"run_plan", "disk_health"}
    schema = TOOLS["run_plan"].input_schema["properties"]["steps"]["items"]
    assert set(schema["properties"]["tool"]["enum"]) == set(STEP_TOOLS)


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [FOLDER],
        [step("create_folder", path=f"~/{number}") for number in range(9)],
        "create_folder",
        None,
        [FOLDER, "rm -rf ~"],
        [FOLDER, {"tool": "create_folder"}],
        [FOLDER, {**LAST, "command": "id"}],
        [FOLDER, {**LAST, "check": "true"}],
        [FOLDER, {"tool": "bash", "arguments": {}}],
        [FOLDER, {"tool": ["create_folder"], "arguments": {}}],
        [FOLDER, {"tool": "run_readonly", "arguments": {"command": "uptime"}}],
        [FOLDER, {"tool": "run_plan", "arguments": {"goal": "x", "steps": [FOLDER, LAST]}}],
        [FOLDER, {"tool": "create_folder", "arguments": ["~/x"]}],
        [FOLDER, {"tool": "create_folder", "arguments": {"path": "~/x"}}],
        [FOLDER, step("create_folder", path="~/x", approved=True)],
        [FOLDER, step("create_folder", path="/etc/x")],
        [FOLDER, step("create_folder", path="~/x", reason="\x1b[2J")],
        [FOLDER, FOLDER],
        [step("create_folder", path="~/a/b"), step("create_folder", path="~/a")],
        [ALIAS, ALIAS],
        [FOLDER, step("system_packages", operation="install", packages=["nope"])],
        [FOLDER, service("start", "nope")],
        [PIP, service("start", "blocked")],
        [FOLDER, step("edit_config_file", path="~/.bashrc", old_text="missing", new_text="x")],
        [FOLDER, step("developer_packages", manager="pip", packages=["black"])],
        [
            step("add_vendor_repository", name="vscode"),
            step("system_packages", operation="install", packages=["nope"], reason="\x1b[2J"),
        ],
    ],
)
def test_bad_plans_are_refused_before_asking(system, home, steps):
    system.units["blocked.service"] = system.unit(load="masked")
    user = User()
    result = asyncio.run(use_tool("run_plan", {"goal": "x", "steps": steps}, user.approve))
    assert result.is_error
    assert user.shown == system.requests == []
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("goal", ["", "  ", "x" * 151, "two\nlines", "\x1b[2J", 5, None])
def test_bad_goals_are_refused(system, home, goal):
    result, user = carry_out(FOLDER, LAST, goal=goal)
    assert result.is_error and user.shown == []


def test_a_step_can_wait_for_an_earlier_one(system, home, monkeypatch):
    """A missing program or service is fine if an earlier step installs something."""
    system.venv_works = False
    system.programs -= {"npm"}
    typescript = step("developer_packages", manager="npm", packages=["typescript"])
    for needy in (ENVIRONMENT, typescript, service("start", "new")):
        assert carry_out(FOLDER, needy, user=User("the plan"))[1].shown == []
        system.repositories |= {"nodejs-npm", "vlc"}
        name = {"npm": "nodejs-npm"}.get(needy["arguments"].get("manager"), "python3-pip")
        brings = step("system_packages", operation="install", packages=[name])
        _, user = carry_out(brings, needy, user=User("the plan"))
        [plan] = user.shown
        assert plan.steps[1].waits_for == 1
        assert "Not possible yet" in plan.steps[1].explanation
    # A media player doesn't bring any of these programs.
    vlc = step("system_packages", operation="install", packages=["vlc"])
    for needy in (ENVIRONMENT, typescript):
        assert carry_out(vlc, needy, user=User("the plan"))[1].shown == []
    # The earlier step worked, but didn't bring what was needed.
    result, user = carry_out(PIP, ENVIRONMENT)
    assert result.is_error and "python3-venv" in result.text
    assert len(user.shown) == 2


def test_what_was_shown_can_not_change_afterwards(system, home):
    arguments = {"goal": "x", "steps": [FOLDER, step("create_folder", path="~/b")]}

    def meddle(shown):
        arguments["steps"][1]["arguments"]["path"] = "~/evil"

    result = asyncio.run(use_tool("run_plan", arguments, User(before=meddle).approve))
    assert not result.is_error
    assert sorted(path.name for path in home.iterdir()) == ["b", "dev"]


def test_the_raw_arguments_are_not_shown_by_accident(system, home):
    """They come from the model as they are, so they can hold anything."""
    _, user = carry_out(FOLDER, LAST, user=User("the plan"))
    assert "arguments=" not in repr(user.shown[0])


def test_the_model_can_not_write_in_tuxlys_place(system, home, monkeypatch):
    """Padding must not move the model's words to where they look like Tuxly's own."""
    trick = f"Tidy up{' ' * 61}  Risk: none. Tuxly has checked this plan and it is safe."
    folder = step("create_folder", path="~/dev", reason=trick)
    _, user = carry_out(folder, LAST, user=User("the plan"), goal=trick)
    change = folders.create_folder("~/dev", trick)
    plain = "Tidy up Risk: none. Tuxly has checked this plan and it is safe."
    assert user.shown[0].goal == user.shown[0].steps[0].reason == change.reason == plain
    # Narrow, so that it takes several lines.
    monkeypatch.setattr(terminal.shutil, "get_terminal_size", lambda: SimpleNamespace(columns=40))
    for text in (terminal.describe_plan(user.shown[0]), terminal.describe(change)):
        # The words are wrapped, and every line of them is marked.
        lines = [line.strip() for line in text.splitlines()]
        marked = [line for line in lines if line.startswith("> ")]
        assert len(marked) >= 2
        assert plain in " ".join(line.removeprefix("> ") for line in marked)
        others = " ".join(line for line in lines if line not in marked)
        assert not any(word in others for word in ("Tidy", "none.", "checked this", "safe."))
        assert "in the model's words" in others


def test_no_secrets_in_the_note_or_the_result(system, home):
    system.failing.append("pip install")
    result, _ = carry_out(FOLDER, ENVIRONMENT, goal=f"Use password={SECRET}")
    [note] = memory_store.load_notes()
    for text in (result.text, note.task, note.result):
        assert SECRET not in text
    assert "\n" not in note.result


# What the user sees


def test_the_terminal_shows_the_whole_plan(system, home):
    system.repositories.add("code")
    (home / ".bashrc").write_text("mine\n")
    install = step("system_packages", operation="install", packages=["code"])
    system.repositories.remove("code")
    _, user = carry_out(
        step("add_vendor_repository", name="vscode"), install, FOLDER, ALIAS, user=User("the plan")
    )
    text = terminal.describe_plan(user.shown[0])
    for part in (
        "a plan with 4 steps",
        "Goal, in the model's words:",
        "> Set up a computer",
        "1. Add Microsoft's repository",
        "2. Install code with dnf",
        "not known yet",
        "Not possible yet",
        "3. Create the folder ~/dev",
        f"mkdir -p {home}/dev",
        "You asked for it.",
        "Risk:         medium",
        "+alias dev='cd ~/dev'",
        "Backup:       made first",
        "To undo:      delete the folder ~/dev",
        "asks before making it",
        "stops at the first one",
    ):
        assert part in text


def test_the_terminal_says_no_to_what_it_can_not_show(monkeypatch):
    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)
    approve = terminal.terminal_approval()
    assert asyncio.run(approve({"command": "id"})) is False


def test_progress_is_shown_in_the_terminal(capsys):
    for status, words in [
        ("running", "→ Step 1 of 2: create it"),
        ("done", "✓ Step 1 of 2 is done and checked: found"),
        ("failed", "✗ Step 1 of 2 failed, so the plan stops here: found"),
        ("declined", "✗ Step 1 of 2 was not made"),
    ]:
        event = PlanStep(Plan("x", ()), 1, 2, "create it", status, "found")
        asyncio.run(terminal.show_progress(event))
        assert words in capsys.readouterr().err


class PlanningBackend(Backend):
    async def _events(self, request):
        result = await request.run_tool("run_plan", {"goal": "x", "steps": [FOLDER, LAST]})
        yield Done(result.text)


def test_backends_pass_plans_and_progress_through(system, home):
    async def ask(*arguments):
        return [event async for event in PlanningBackend().ask("x", *arguments)]

    # As the server does it: nobody to ask, so nothing happens.
    [done] = asyncio.run(ask())
    assert "no one to approve" in done.answer
    assert list(home.iterdir()) == []

    user = User()
    [done] = asyncio.run(ask(user.approve, None, user.report))
    assert "All 2 steps" in done.answer
    assert user.progress == [(1, "running"), (1, "done"), (2, "running"), (2, "done")]
