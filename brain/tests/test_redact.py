import time

import pytest

from tuxly_brain.tools import run_tool
from tuxly_brain.tools.redact import HIDDEN, redact

SECRET = "hunter2hunter2"


@pytest.mark.parametrize(
    "text",
    [
        f"password={SECRET}",
        f"Password: {SECRET}",
        f'"password": "{SECRET}"',
        f"password='{SECRET} {SECRET}'",
        f"WIFI_PASSWORD={SECRET}",
        f"802-11-wireless-security.psk: {SECRET}",
        f"wpa_passphrase={SECRET}",
        f"AWS_SECRET_ACCESS_KEY={SECRET}",
        f"api-key = {SECRET}",
        f"https://example.com/?user=sam&access_token={SECRET}&x=1",
        f"app --password {SECRET} --verbose",
        f"app --api-key={SECRET}",
        f"Authorization: Bearer {SECRET}",
        f"authorization: basic {SECRET}",
        f"https://sam:{SECRET}@example.com/repo.git",
        f"-----BEGIN OPENSSH PRIVATE KEY-----\n{SECRET}\n-----END OPENSSH PRIVATE KEY-----",
        f"-----BEGIN PRIVATE KEY-----\n{SECRET}\ncut off here",
    ],
)
def test_named_secrets_are_hidden(text):
    assert SECRET not in redact(text)
    assert HIDDEN in redact(text)


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-" + "aB3_" * 10,
        "ghp_" + "aB3d" * 9,
        "github_pat_" + "aB3d" * 9,
        "glpat-" + "aB3d" * 5,
        "xoxb-1234567890-abcdef",
        "AKIAIOSFODNN7EXAMPLE",
        "AIza" + "aB3d" * 9,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcDEF123",
        "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MEFCQ0RFRg",
    ],
)
def test_recognisable_secrets_are_hidden_anywhere(secret):
    assert redact(f"app[1]: got {secret} from server") == f"app[1]: got {HIDDEN} from server"


def test_machine_id_is_hidden():
    assert redact("Machine ID: " + "0f" * 16) == f"Machine ID: {HIDDEN}"


@pytest.mark.parametrize(
    "text",
    [
        "NetworkManager-config-connectivity-fedora-1.54.0-2.fc45.noarch",
        "sshd[812]: Failed password for sam from 192.168.1.5 port 22 ssh2",
        "Device CA:83:6E:49:8D:FC JBL TUNE770NC-LE",
        "/dev/nvme0n1p6: UUID=f3f845f0-bb0b-446c-b72a-01e220c9e110",
        "commit 5836cdf0a1b2c3d4e5f60718293a4b5c6d7e8f90",
        "gnome-keyring-daemon: the password prompt was cancelled",
        "http://127.0.0.1:8765/health",
        "alsa_output.pci-0000_05_00.6.HiFi__Speaker__sink",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def test_long_text_is_fast():
    started = time.monotonic()
    for text in (
        "a" * 300_000,
        "-" * 300_000,
        "password" * 40_000,
        "://a:" * 60_000,
        "eyJ" * 99_999,
    ):
        redact(text)
    assert time.monotonic() - started < 5


def test_the_other_tools_hide_secrets_too(commands):
    commands.reply("journalctl", stdout=f"app: token={SECRET}")
    assert SECRET not in run_tool("recent_logs", {}).text
