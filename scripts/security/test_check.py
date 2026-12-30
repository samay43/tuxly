"""Shows that the scans still catch something. Each CI job runs the class for its scanner first.

The bait is made up while the tests run and only lives in a temporary folder, so the repository
itself never has a secret or a vulnerable dependency in it.
"""

import json
import os
import secrets
import string
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import check


def judged(findings, exceptions=()):
    output = StringIO()
    with redirect_stdout(output):
        passed = check.judge(findings, list(exceptions))
    return passed, output.getvalue()


class InTemporaryFolder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def pretend(self, tool, report, code):
        """Replace a scanner with a program that prints this report."""
        programs = self.folder / "programs"
        programs.mkdir(exist_ok=True)
        (programs / "report.json").write_text(json.dumps(report))
        program = programs / tool
        program.write_text(f'#!/bin/sh\ncat "{programs}/report.json"\nexit {code}\n')
        program.chmod(0o755)
        path = mock.patch.dict(os.environ, PATH=f"{programs}:{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)


class Exceptions(InTemporaryFolder):
    def setUp(self):
        super().setUp()
        ids = frozenset({"GHSA-1", "CVE-1"})
        self.finding = check.Finding(ids, "package", "package 1.0: GHSA-1")
        self.entry = {"id": "CVE-1", "where": "package", "reason": "Tuxly never calls it."}

    def read(self, text):
        file = self.folder / "exceptions.toml"
        file.write_text(text)
        return check.read_exceptions("npm", file)

    def test_a_finding_fails_unless_it_has_an_exception(self):
        self.assertFalse(judged([self.finding])[0])
        passed, output = judged([self.finding], [self.entry])
        self.assertTrue(passed)
        self.assertIn("Tuxly never calls it.", output)

    def test_an_exception_only_covers_its_own_package_and_problem(self):
        for change in ({"where": "other"}, {"id": "CVE-2"}):
            passed, output = judged([self.finding], [self.entry | change])
            self.assertFalse(passed)
            self.assertIn("isn't used", output)

    def test_an_exception_needs_a_reason(self):
        good = '[[npm]]\nid = "CVE-1"\nwhere = "package"\n'
        self.assertEqual(len(self.read(good + 'reason = "Not used."')), 1)
        for text in (good, good + 'reason = " "', good + "reason = 1", '[[nmp]]\nid = "CVE-1"'):
            with self.assertRaises(check.ScanFailed):
                self.read(text)

    def test_the_exceptions_in_the_repository_are_valid(self):
        for kind in ("python", "npm", "codeql"):
            check.read_exceptions(kind)


class Python(InTemporaryFolder):
    def install(self, name, version):
        # The scanner only reads the name and version, so nothing vulnerable is downloaded.
        info = self.folder / f"{name.replace('-', '_')}-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")

    def test_a_vulnerable_package_fails(self):
        self.install("jinja2", "2.4.1")
        findings = check.python_findings(self.folder)
        self.assertTrue(any("CVE-2014-1402" in finding.ids for finding in findings))
        self.assertFalse(judged(findings)[0])

    def test_a_package_that_cannot_be_audited_fails(self):
        self.install("jinja2", "2.4.1")
        self.install("tuxly-brain", "0.0.1")
        self.install("tuxly-no-such-package", "0.0.1")
        skipped = [f.where for f in check.python_findings(self.folder) if "not-audited" in f.ids]
        self.assertEqual(skipped, ["tuxly-no-such-package"])

    def test_a_report_that_does_not_add_up_is_not_a_clean_result(self):
        report = {"dependencies": [{"name": "a", "version": "1", "vulns": []}]}
        self.pretend("pip-audit", report, 0)
        self.assertEqual(check.python_findings(self.folder), [])
        self.pretend("pip-audit", report, 1)
        with self.assertRaises(check.ScanFailed):
            check.python_findings(self.folder)

    def test_an_empty_folder_is_not_a_clean_result(self):
        with self.assertRaises(check.ScanFailed):
            check.python_findings(self.folder)


class Npm(InTemporaryFolder):
    def lock(self, group, name, version):
        package = {"name": "bait", "version": "1.0.0", group: {name: version}}
        entry = {"version": version, "dev": group == "devDependencies"}
        packages = {"": package, f"node_modules/{name}": entry}
        lock = {"name": "bait", "version": "1.0.0", "lockfileVersion": 3, "packages": packages}
        (self.folder / "package.json").write_text(json.dumps(package))
        (self.folder / "package-lock.json").write_text(json.dumps(lock))

    def blocking(self):
        return {finding.blocks for finding in check.npm_findings(self.folder)}

    def test_a_vulnerable_package_fails(self):
        self.lock("dependencies", "lodash", "4.17.4")
        # It has moderate and serious problems. In a package that ships, all of them count.
        self.assertEqual(self.blocking(), {True})
        self.assertFalse(judged(check.npm_findings(self.folder))[0])

    def test_only_serious_problems_fail_in_development_tools(self):
        self.lock("devDependencies", "lodash", "4.17.4")
        self.assertEqual(self.blocking(), {True, False})
        self.assertFalse(judged(check.npm_findings(self.folder))[0])

    def test_a_report_that_does_not_add_up_is_not_a_clean_result(self):
        advisory = {
            "url": "https://github.com/advisories/GHSA-1",
            "name": "a",
            "range": "<2",
            "severity": "high",
            "title": "Bad",
        }

        def report(**packages):
            vulnerable = {name: {"via": via} for name, via in packages.items()}
            total = {"dependencies": {"total": 3}}
            return {"vulnerabilities": vulnerable, "metadata": total}

        self.pretend("npm", report(), 0)
        self.assertEqual(check.npm_findings(self.folder), [])
        # b and c are only affected because they use a.
        self.pretend("npm", report(a=[advisory], b=["a"], c=["b"]), 1)
        self.assertEqual([f.where for f in check.npm_findings(self.folder)], ["a"])
        for packages in ({}, {"b": []}, {"b": ["c"], "c": ["b"]}, {"a": [advisory], "b": ["x"]}):
            self.pretend("npm", report(**packages), 1)
            with self.subTest(packages), self.assertRaises(check.ScanFailed):
                check.npm_findings(self.folder)

    def test_a_missing_lock_file_is_not_a_clean_result(self):
        (self.folder / "package.json").write_text('{"name": "bait", "version": "1.0.0"}')
        with self.assertRaises(check.ScanFailed):
            check.npm_findings(self.folder)


class Secrets(InTemporaryFolder):
    def setUp(self):
        super().setUp()
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit("README.md", "hello")

    def git(self, *arguments):
        settings = ("user.name=Test", "user.email=test@example.invalid", "commit.gpgsign=false")
        options = [option for setting in settings for option in ("-c", setting)]
        command = ["git", *options, *arguments]
        result = subprocess.run(
            command, cwd=self.folder, check=True, capture_output=True, text=True
        )
        return result.stdout.strip()

    def commit(self, name, text):
        file = self.folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message=test")

    @staticmethod
    def token():
        # Put together here, so that this file doesn't look like it has a token in it.
        letters = string.ascii_letters + string.digits
        return "gh" + "p_" + "".join(secrets.choice(letters) for _ in range(36))

    def found(self, **options):
        return {finding.where for finding in check.secret_findings(self.folder, **options)}

    def test_a_secret_that_was_removed_again_fails(self):
        self.commit("notes.txt", f"token = {self.token()}")
        self.commit("notes.txt", "nothing here")
        findings = check.secret_findings(self.folder)
        self.assertEqual({finding.where for finding in findings}, {"notes.txt"})
        self.assertFalse(judged(findings)[0])

    def test_a_secret_added_in_a_merge_fails(self):
        self.git("switch", "--quiet", "--create=side")
        self.commit("side.txt", "side")
        self.git("switch", "--quiet", "main")
        self.commit("main.txt", "main")
        self.git("merge", "--quiet", "--no-commit", "side")
        self.commit("merged.txt", f"token = {self.token()}")
        self.assertEqual(self.found(), {"merged.txt"})

    def test_a_comment_cannot_hide_a_secret(self):
        self.commit("notes.txt", f"token = {self.token()} # gitleaks:allow")
        self.assertEqual(self.found(), {"notes.txt"})

    def test_an_ignore_file_cannot_hide_a_secret(self):
        self.commit("notes.txt", f"token = {self.token()}")
        commit = self.git("rev-parse", "HEAD")
        ignore = f"{commit}:notes.txt:github-pat:1\n"
        with tempfile.TemporaryDirectory() as elsewhere:
            Path(elsewhere, ".gitleaksignore").write_text(ignore)
            before = Path.cwd()
            self.addCleanup(os.chdir, before)
            os.chdir(elsewhere)
            self.assertEqual(self.found(), {"notes.txt"})
            os.chdir(before)
        (self.folder / ".gitleaksignore").write_text(ignore)
        with self.assertRaises(check.ScanFailed):
            self.found()

    def test_the_exception_only_covers_the_placeholder(self):
        name = "brain/tests/test_redact.py"
        accepted = (check.REPOSITORY / name).read_text(encoding="utf-8")
        self.commit(name, accepted)
        self.assertEqual(self.found(), set())
        dashes = "-" * 5
        body = secrets.token_urlsafe(200)
        key = f"{dashes}BEGIN PRIVATE KEY{dashes}\n{body}\n{dashes}END PRIVATE KEY{dashes}\n"
        self.commit(name, f"{accepted}\n{key}\ntoken = {self.token()}\n")
        found = {id_ for finding in check.secret_findings(self.folder) for id_ in finding.ids}
        self.assertEqual(found, {"private-key", "github-pat"})

    def test_the_exception_for_curl_only_covers_the_placeholder(self):
        name = "brain/tests/test_project_folder.py"
        # Put together here, for the same reason as the token above.
        accepted = f"RUN x && {'curl'} {'-u'} me:{{SECRET}} https://x.org"
        self.commit(name, accepted)
        self.assertEqual(self.found(), set())
        self.commit(name, accepted.replace("{SECRET}", secrets.token_urlsafe(20)))
        self.assertEqual(self.found(), {name})
        self.commit("other.py", accepted)
        self.assertEqual(self.found(), {name, "other.py"})

    def test_other_branches_are_scanned_when_asked(self):
        self.git("switch", "--quiet", "--create=side")
        self.commit("side.txt", f"token = {self.token()}")
        self.git("switch", "--quiet", "main")
        self.assertEqual(self.found(), set())
        self.assertEqual(self.found(every_branch=True), {"side.txt"})

    def test_half_a_history_is_not_a_clean_result(self):
        self.commit("second.txt", "second")
        clone = self.folder / "clone"
        self.git("clone", "--quiet", "--depth=1", self.folder.as_uri(), str(clone))
        with self.assertRaises(check.ScanFailed):
            check.secret_findings(clone)

    def test_a_folder_without_a_history_is_not_a_clean_result(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(check.ScanFailed):
            check.secret_findings(Path(folder))

    def test_a_broken_history_is_not_a_clean_result(self):
        (self.folder / ".git" / "refs" / "heads" / "main").write_text("0" * 39 + "1\n")
        with self.assertRaises(check.ScanFailed):
            check.secret_findings(self.folder)


class Codeql(InTemporaryFolder):
    def write(self, *results, successful=True):
        run = {"invocations": [{"executionSuccessful": successful}], "results": list(results)}
        (self.folder / "python.sarif").write_text(json.dumps({"runs": [run]}))

    def test_a_result_fails_unless_it_has_an_exception(self):
        (self.folder / "a.py").write_text("import os\n\n    bait()\n")
        place = {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 3}}
        result = {
            "ruleId": "py/bait",
            "message": {"text": "Bad."},
            "locations": [{"physicalLocation": place}],
        }
        self.write(result)
        findings = check.codeql_findings(self.folder, self.folder)
        passed, output = judged(findings)
        self.assertFalse(passed)
        self.assertIn("a.py:3: py/bait: Bad.", output)
        entry = {"id": "py/bait", "where": "a.py", "line": "bait()", "reason": "It is bait."}
        self.assertTrue(judged(findings, [entry])[0])
        # Another finding of the same rule in the same file is not covered.
        self.assertFalse(judged(findings, [entry | {"line": "other()"}])[0])
        # Nor is the same code in a second place, until someone looked at that as well.
        self.assertFalse(judged(findings * 2, [entry])[0])
        self.assertTrue(judged(findings * 2, [entry, entry])[0])

    def test_no_results_pass(self):
        self.write()
        self.assertEqual(check.codeql_findings(self.folder), [])

    def test_missing_results_are_not_a_clean_result(self):
        with self.assertRaises(check.ScanFailed):
            check.codeql_findings(self.folder)
        self.write(successful=False)
        with self.assertRaises(check.ScanFailed):
            check.codeql_findings(self.folder)
        for runs in ([], [{"results": []}], [{"results": [], "invocations": []}]):
            (self.folder / "python.sarif").write_text(json.dumps({"runs": runs}))
            with self.subTest(runs), self.assertRaises(check.ScanFailed):
                check.codeql_findings(self.folder)


if __name__ == "__main__":
    unittest.main()
