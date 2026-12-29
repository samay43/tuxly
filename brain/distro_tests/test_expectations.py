"""The list of expected failures must not hide any other failure."""

import pytest
from expectations import EXPECTED, NOT_INSTALLED, Ran, problem

DNF_PLAN = """\
Package        Arch   Version         Repository      Size
Removing:
 pciutils-libs x86_64 0:3.15.0-2.fc45 fedora      99.3 KiB
Removing dependent packages:
 pciutils      x86_64 0:3.15.0-2.fc45 fedora     300.5 KiB
 pciutils-meta noarch 0:3.15.0-2.fc45 fedora       0.0   B

Transaction Summary:
 Removing:           3 packages


After this operation, 400 KiB will be freed (install 0 B, remove 400 KiB).
Operation aborted by the user."""
DNF = "dnf --assumeno remove pciutils-libs"
FINDMNT = "findmnt --json --list --nofsroot -t btrfs -o SOURCE,TARGET"
DU = "du: cannot access '/var/cache/dnf': No such file or directory"


def _problem(command: str, code: int | None, output: str, distribution: str = "fedora"):
    return problem(Ran(tuple(command.split()), code, output), distribution)


@pytest.mark.parametrize(
    ("command", "code", "output"),
    [
        ("lscpu", 0, "anything"),
        ("lsusb", 1, ""),
        (FINDMNT, 1, ""),
        (DNF, 1, DNF_PLAN),
        ("du -x /var", 1, f"4\t/var\0\n{DU}\n{DU}"),
        ("du -x /var/cache/dnf", 1, DU),
        ("apt list --installed", None, NOT_INSTALLED),
    ],
)
def test_expected(command, code, output):
    assert _problem(command, code, output) is None


@pytest.mark.parametrize(
    ("command", "code", "output"),
    [
        # A crash, with or without a familiar message.
        *[(expected.command, -11, "") for expected in EXPECTED],
        ("lsusb", -11, ""),
        (FINDMNT, -11, ""),
        (DNF, -11, DNF_PLAN),
        # Another error code than usual.
        ("lsusb", 2, ""),
        # Something else that dnf says before, inside or after its plan.
        (DNF, 1, f"Problem: nothing provides libx.so.1\n{DNF_PLAN}"),
        (DNF, 1, DNF_PLAN.replace("\n\nTransaction", "\nProblem: nothing provides x\n\nTrans")),
        (DNF, 1, DNF_PLAN.replace("\nAfter", "\nProblem: nothing provides libx.so.1\nAfter")),
        (DNF, 1, DNF_PLAN.replace(" pciutils  ", " Problem: nothing provides x  ")),
        ("du -x /var", 1, f"{DU}\ndu: unrecognized option '--x'"),
        # Something that is only expected on the other distribution.
        ("dpkg-query -W -- tuxly-no-such-package", 1)
        + ("dpkg-query: no packages found matching tuxly-no-such-package",),
        ("rpm -q bash", None, NOT_INSTALLED),
    ],
)
def test_not_expected(command, code, output):
    assert _problem(command, code, output) is not None
