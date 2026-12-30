"""Shows that the check notices a missing package, and tells it apart from a network problem.

`Live` asks the real sources, about bait that is made up while it runs. The other tests use replies
as the sources gave them in December 2026.
"""

import json
import secrets
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest import mock

import check

LIST = """
Browsers:
  - app: Internet Explorer
    alternatives:
      - name: Firefox
        difference: Newer.
        flathub: org.mozilla.firefox
        verified: true
        dnf: firefox
  - app: Media Player
    alternatives:
      - name: VLC
        difference: Plays more.
        flathub: org.videolan.VLC
        verified: false
        dnf: vlc
        apt: vlc
"""
FEDORA = {"epoch": "1", "version": "3.0.24", "release": "3.fc45", "repo": "release"}
RELEASES = {
    "releases": [
        {"id_prefix": prefix, "version": version}
        for prefix, version in (
            ("FEDORA-EPEL", "10.4"),
            ("FEDORA", "9"),
            ("FEDORA", "45"),
            ("FEDORA", "44"),
            ("FEDORA-FLATPAK", "46"),
        )
    ]
}
SERIES = {
    "entries": [
        {"name": name, "version": version, "supported": supported}
        for name, version, supported in (
            ("unreleased", "28.04", False),
            ("tenacious", "27.04", False),
            ("stonking", "26.10", True),
            ("resolute", "26.04", True),
            ("noble", "24.04", True),
        )
    ]
}


class Sources:
    """Stands in for the three websites. `packages` has the versions of what exists."""

    def __init__(self):
        self.packages = {
            "flathub": {"org.mozilla.firefox": True, "org.videolan.VLC": False},
            "dnf": {"bash", "firefox", "vlc"},
            "apt": {"bash": "5.3-2", "vlc": "3.0.23-1"},
        }
        self.old_apps = set()
        self.broken = {}  # What to answer to addresses with this text
        self.asked = []

    def __call__(self, request, timeout):
        url = request.full_url
        self.asked.append(url)
        for text, answer in self.broken.items():
            if text in url:
                if isinstance(answer, Exception):
                    raise answer
                return BytesIO(answer)
        answer = self.answer(url, url.split("?")[0].split("/"))
        if isinstance(answer, int):
            raise urllib.error.HTTPError(url, answer, "", {}, BytesIO())
        return BytesIO(json.dumps(answer).encode())

    def answer(self, url, parts):
        if "bodhi" in url:
            return RELEASES
        if "mdapi" in url:
            return FEDORA if parts[-3:-1] == ["f45", "pkg"] and parts[-1] in self.dnf else 400
        if url.endswith("/series"):
            return SERIES
        if "launchpad" in url:
            assert "resolute%2Famd64" in url and "exact_match=true" in url
            name = url.split("binary_name=")[1].split("&")[0]
            version = self.packages["apt"].get(name)
            entry = {"binary_package_name": name, "binary_package_version": version}
            return {"entries": [entry] if version else []}
        apps = self.packages["flathub"]
        if "/appstream/" in url:
            return {"id": parts[-1]} if parts[-1] in apps else 404
        if "/eol/message/" in url:
            return "This application is end-of-life." if parts[-1] in self.old_apps else None
        return {"verified": apps.get(parts[-2], False)}

    @property
    def dnf(self):
        return self.packages["dnf"]


def run(text):
    """The exit code and what was printed, for this list."""
    output = StringIO()
    with tempfile.TemporaryDirectory() as folder, redirect_stdout(output):
        path = Path(folder) / "list.yaml"
        path.write_text(text, encoding="utf-8")
        code = check.main([str(path)])
    return code, output.getvalue()


class Check(unittest.TestCase):
    def setUp(self):
        self.sources = Sources()
        for patch in (
            mock.patch("urllib.request.urlopen", self.sources),
            mock.patch("time.sleep"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_good_list_passes(self):
        code, output = run(LIST)
        self.assertEqual(code, 0, output)
        self.assertIn("All 5 packages exist.", output)
        self.assertIn("Fedora 45", output)
        self.assertIn("Ubuntu 26.04 LTS", output)

    def test_a_missing_package_fails_and_names_the_entry(self):
        for key, name, source in (
            ("flathub", "org.videolan.VLC", "Flathub"),
            ("dnf", "vlc", "Fedora 45"),
            ("apt", "vlc", "Ubuntu 26.04 LTS"),
        ):
            with self.subTest(key):
                self.setUp()
                if key == "dnf":
                    self.sources.dnf.remove(name)
                else:
                    del self.sources.packages[key][name]
                code, output = run(LIST)
                self.assertEqual(code, 1)
                self.assertIn(
                    f"WRONG     Browsers, Media Player (VLC): {name} is not in {source}\n", output
                )
                self.assertNotIn("Internet Explorer", output)
                self.assertNotIn("Network problem", output)

    def test_every_entry_with_the_package_is_named(self):
        again = LIST.split("Browsers:\n")[1].replace("Media Player", "Zune")
        again = again.replace("Internet Explorer", "Netscape")
        self.sources.dnf.remove("vlc")
        code, output = run(f"{LIST}Players:\n{again}")
        self.assertEqual(code, 1)
        self.assertIn("Browsers, Media Player (VLC): vlc", output)
        self.assertIn("Players, Zune (VLC): vlc", output)

    def test_a_network_problem_is_not_a_missing_package_and_not_a_clean_result(self):
        down = urllib.error.URLError("Connection reset by peer")
        slow = TimeoutError("timed out")
        error = urllib.error.HTTPError("", 503, "", {}, BytesIO())
        page = b"<html>Down for maintenance</html>"
        for name, address in (("Flathub", "flathub"), ("Fedora", "mdapi"), ("Ubuntu", "launchpad")):
            nested = b"[" * 100_000
            for problem in (down, slow, error, page, nested, b"{}", b"[]", b'""'):
                with self.subTest(name, problem=problem):
                    self.setUp()
                    self.sources.broken = {address: problem}
                    code, output = run(LIST)
                    self.assertEqual(code, 2, output)
                    self.assertIn(f"NO ANSWER {name}: ", output)
                    self.assertIn("Network problem", output)
                    self.assertNotIn("WRONG", output)
                    self.assertNotIn("packages exist", output)

    def test_a_source_that_stops_in_the_middle_is_noticed(self):
        down = urllib.error.URLError("Connection reset by peer")
        error = urllib.error.HTTPError("", 503, "", {}, BytesIO())
        for address in ("appstream/org.videolan", "f45/pkg/vlc", "binary_name=vlc"):
            for problem in (down, error):
                with self.subTest(address, problem=problem):
                    self.setUp()
                    self.sources.broken = {address: problem}
                    code, output = run(LIST)
                    self.assertEqual(code, 2)
                    self.assertNotIn("WRONG", output)

    def test_a_source_that_denies_everything_is_not_believed(self):
        """Fedora's gives the same error for a missing package and for a release it doesn't know."""
        self.sources.packages = {"flathub": {}, "dnf": set(), "apt": {}}
        code, output = run(LIST)
        self.assertEqual(code, 2)
        self.assertEqual(output.count("doesn't exist"), 3)
        self.assertNotIn("WRONG", output)

    def test_a_source_that_knows_everything_is_not_believed(self):
        self.sources.dnf.add(check.NO_SUCH_NAME)
        code, output = run(LIST)
        self.assertEqual(code, 2)
        self.assertIn(f"NO ANSWER Fedora: it says that even {check.NO_SUCH_NAME} exists", output)

    def test_a_missing_package_is_still_named_when_another_source_is_down(self):
        self.sources.dnf.remove("vlc")
        self.sources.broken = {"launchpad": urllib.error.URLError("no route")}
        code, output = run(LIST)
        self.assertEqual(code, 1)
        self.assertIn("vlc is not in Fedora 45", output)
        self.assertIn("NO ANSWER Ubuntu", output)

    def test_a_short_interruption_is_no_problem(self):
        first = iter([True])

        def once(request, timeout):
            if "f45/pkg/vlc" in request.full_url and next(first, False):
                raise ConnectionResetError
            return self.sources(request, timeout)

        with mock.patch("urllib.request.urlopen", once):
            self.assertEqual(run(LIST)[0], 0)

    def test_it_waits_as_long_as_a_source_asks_for(self):
        for seconds, code, waits in (("40", 0, [40]), ("3600", 2, []), ("soon", 0, [2])):
            with self.subTest(seconds):
                self.setUp()
                first = iter([True] if code == 0 else [True] * 99)

                def busy(request, timeout, first=first, seconds=seconds):
                    if "f45/pkg/vlc" in request.full_url and next(first, False):
                        headers = {"Retry-After": seconds}
                        raise urllib.error.HTTPError("", 429, "", headers, BytesIO())
                    return self.sources(request, timeout)

                with mock.patch("urllib.request.urlopen", busy):
                    self.assertEqual(run(LIST)[0], code)
                slept = [call.args[0] for call in check.time.sleep.call_args_list]
                self.assertEqual([pause for pause in slept if pause], waits)

    def test_a_single_wrong_answer_is_not_believed(self):
        first = iter([True])

        def once(request, timeout):
            if "f45/pkg/vlc" in request.full_url and next(first, False):
                raise urllib.error.HTTPError(request.full_url, 400, "", {}, BytesIO())
            return self.sources(request, timeout)

        with mock.patch("urllib.request.urlopen", once):
            self.assertEqual(run(LIST)[0], 0)

    def test_changes_on_flathub_are_noticed(self):
        self.sources.packages["flathub"]["org.mozilla.firefox"] = False
        self.sources.old_apps.add("org.videolan.VLC")
        code, output = run(LIST)
        self.assertEqual(code, 1)
        self.assertIn("org.mozilla.firefox has `verified: true`, but Flathub", output)
        self.assertIn("org.videolan.VLC gets no more updates", output)

    def test_an_ubuntu_package_that_only_fetches_a_snap_fails(self):
        self.sources.packages["apt"]["vlc"] = "1:1snap1-0ubuntu9.1"
        code, output = run(LIST)
        self.assertEqual(code, 1)
        self.assertIn("Browsers, Media Player (VLC): vlc only fetches a snap", output)

    def test_a_list_that_cannot_be_read_fails(self):
        code, output = run(LIST.replace("dnf: vlc", "dnf: -vlc"))
        self.assertEqual(code, 1)
        self.assertIn("(VLC): dnf is not a valid ID", output)
        self.assertEqual(self.sources.asked, [])


class Live(unittest.TestCase):
    def test_a_made_up_id_fails(self):
        bait = f"tuxly-{secrets.token_hex(8)}"
        for key, real, name in (
            ("flathub", "flathub: org.videolan.VLC", f"org.example.{bait}"),
            ("dnf", "dnf: vlc", bait),
            ("apt", "apt: vlc", bait),
        ):
            with self.subTest(key):
                code, output = run(LIST.replace(real, f"{key}: {name}"))
                print(output)
                self.assertEqual(code, 1, "It didn't fail because of the bait.")
                wrong = [line for line in output.splitlines() if line.startswith("WRONG")]
                self.assertEqual(len(wrong), 1)
                self.assertIn(f"Browsers, Media Player (VLC): {name} is not in ", wrong[0])


if __name__ == "__main__":
    unittest.main()
