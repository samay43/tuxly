"""Runs the security scanners and decides whether their findings fail the check.

The scanners find the problems. This adds what they lack: one file for exceptions that needs a
reason for each, one policy for npm, and failing when a scanner didn't really scan anything.
Uses only the standard library, so that CI and contributors can run it without installing it.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[2]
EXCEPTIONS = Path(__file__).with_name("exceptions.toml")
GITLEAKS_CONFIG = REPOSITORY / ".gitleaks.toml"
# In packages that only build or test Tuxly, smaller problems are reported but don't fail.
SERIOUS = {"high", "critical"}


class ScanFailed(Exception):
    """The scan itself didn't work, which must never look like a clean result."""


@dataclass(frozen=True)
class Finding:
    ids: frozenset[str]  # All names of the same problem, such as its GHSA and CVE numbers.
    where: str  # A package, or a file in the repository.
    text: str
    blocks: bool = True
    line: str = ""  # The code itself, because line numbers change with every edit.


def read_exceptions(kind: str, path: Path = EXCEPTIONS) -> list[dict[str, str]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if unknown := data.keys() - {"python", "npm", "codeql"}:
        raise ScanFailed(f"{path.name}: unknown section {', '.join(sorted(unknown))}")
    entries = data.get(kind, [])
    # For code, a rule and a file would be too wide: the next finding there could be a real one.
    needed = {"id", "where", "reason"} | ({"line"} if kind == "codeql" else set())
    for entry in entries:
        if entry.keys() != needed or not all(
            isinstance(value, str) and value.strip() for value in entry.values()
        ):
            raise ScanFailed(f"{path.name}: each [[{kind}]] needs {', '.join(sorted(needed))}")
    return entries


def judge(findings: list[Finding], exceptions: list[dict[str, str]]) -> bool:
    """Prints every finding and says whether the check passes."""
    passed, used = True, set()
    for finding in findings:
        for number, entry in enumerate(exceptions):
            # The same code can be right in one place and wrong in another, so an exception for
            # code only counts once. An advisory for a package is the same problem everywhere.
            if (
                entry["id"] in finding.ids
                and entry["where"] == finding.where
                and entry.get("line", "") == finding.line
                and not (finding.line and number in used)
            ):
                used.add(number)
                break
        else:
            entry = None
        if entry:
            print(f"accepted  {finding.text}\n          reason: {entry['reason']}")
        elif finding.blocks:
            passed = False
            print(f"FAILED    {finding.text}")
        else:
            print(f"note      {finding.text}")
    for number, entry in enumerate(exceptions):
        if number not in used:
            print(f"note      the exception for {entry['id']} in {entry['where']} isn't used here")
    print("No findings that need action." if passed else "See CONTRIBUTING.md, Security scans.")
    return passed


def _run(command: list[str], folder: Path | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, cwd=folder, capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise ScanFailed(f"{command[0]} is not installed") from error


def _audit(command: list[str], folder: Path | None = None) -> tuple[dict[str, Any], bool]:
    """Returns the report, and whether the tool says that it found something."""
    # Both audit tools exit with 1 for findings and for errors, so only their output can tell.
    result = _run(command, folder)
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict) or "error" in data:
        raise ScanFailed(f"{command[0]} failed:\n{result.stderr or result.stdout}")
    return data, result.returncode != 0


def python_findings(site_packages: Path) -> list[Finding]:
    """Audits the packages that are installed in a folder."""
    report, found = _audit(
        ["pip-audit", "--path", str(site_packages), "--format=json", "--progress-spinner=off"]
    )
    findings, audited = [], 0
    for package in report["dependencies"]:
        name = package["name"]
        if "skip_reason" in package:
            # Tuxly itself isn't on PyPI. Any other package that can't be checked is a finding.
            if name != "tuxly-brain":
                text = f"{name}: {package['skip_reason']}"
                findings.append(Finding(frozenset({"not-audited"}), name, text))
            continue
        audited += 1
        for problem in package["vulns"]:
            ids = frozenset({problem["id"], *problem["aliases"]})
            fixed = ", ".join(problem["fix_versions"]) or "no version yet"
            text = f"{name} {package['version']}: {' '.join(sorted(ids))}, fixed in {fixed}"
            findings.append(Finding(ids, name, text))
    if not audited:
        raise ScanFailed(f"found no packages to audit in {site_packages}")
    if found and not any(package.get("vulns") for package in report["dependencies"]):
        raise ScanFailed("pip-audit reports a problem, but doesn't say which one")
    return list(dict.fromkeys(findings))


def _npm_advisories(folder: Path, *options: str) -> dict[tuple[str, str], dict[str, Any]]:
    report, found = _audit(["npm", "audit", "--package-lock-only", "--json", *options], folder)
    if not report["metadata"]["dependencies"]["total"]:
        raise ScanFailed(f"found no packages to audit in {folder}")
    packages = {name: package["via"] for name, package in report["vulnerabilities"].items()}
    advisories = {
        (advisory["url"].rsplit("/", 1)[-1], advisory["name"]): advisory
        for causes in packages.values()
        for advisory in causes
        if isinstance(advisory, dict)
    }
    # A string instead of an advisory names another package that causes the problem. Following
    # those has to lead to an advisory for every package, or something was left out.
    explained = {name for name, via in packages.items() if any(isinstance(c, dict) for c in via)}
    while more := {n for n in packages.keys() - explained if explained.intersection(packages[n])}:
        explained |= more
    if unexplained := packages.keys() - explained:
        raise ScanFailed(f"npm doesn't say what is wrong with {', '.join(sorted(unexplained))}")
    if found and not advisories:
        raise ScanFailed("npm reports a problem, but doesn't say which one")
    return advisories


def npm_findings(folder: Path) -> list[Finding]:
    """Audits the lock file: strictly for what ships in the window, less so for its tools."""
    shipped = _npm_advisories(folder, "--omit=dev")
    findings = []
    for (id_, name), advisory in _npm_advisories(folder, "--include=dev").items():
        ships = (id_, name) in shipped
        severity = advisory["severity"]
        text = (
            f"{name} {advisory['range']}: {id_}, {severity}, "
            f"{'ships with Tuxly' if ships else 'development only'}: {advisory['title']}"
        )
        findings.append(Finding(frozenset({id_}), name, text, ships or severity in SERIOUS))
    return findings


def codeql_findings(results: Path, repository: Path = REPOSITORY) -> list[Finding]:
    """Reads the SARIF files that CodeQL wrote."""
    files = sorted(results.glob("*.sarif"))
    if not files:
        raise ScanFailed(f"found no CodeQL results in {results}")
    findings = []
    for file in files:
        runs = json.loads(file.read_text(encoding="utf-8"))["runs"]
        finished = [
            run.get("invocations")
            and all(invocation["executionSuccessful"] is True for invocation in run["invocations"])
            for run in runs
        ]
        if not finished or not all(finished):
            raise ScanFailed(f"{file.name} is from a CodeQL run that didn't finish")
        for run in runs:
            for result in run["results"]:
                place = result["locations"][0]["physicalLocation"]
                path = place["artifactLocation"]["uri"]
                number = place.get("region", {}).get("startLine", 1)
                source = (repository / path).read_text(encoding="utf-8").splitlines()
                line = source[number - 1].strip() if number <= len(source) else ""
                text = f"{path}:{number}: {result['ruleId']}: {result['message']['text']}"
                findings.append(Finding(frozenset({result["ruleId"]}), path, text, line=line))
    return findings


def secret_findings(folder: Path, every_branch: bool = False) -> list[Finding]:
    """Looks for secrets in all commits, also ones that were removed again later."""
    shallow = _run(["git", "rev-parse", "--is-shallow-repository"], folder)
    if shallow.stdout.strip() != "false":
        raise ScanFailed(f"{folder} is not a Git repository with its full history")
    # gitleaks always reads this file, and it can't hold a reason.
    if (folder / ".gitleaksignore").exists():
        raise ScanFailed("exceptions belong in .gitleaks.toml, with a reason. Not .gitleaksignore")
    # Without first-parent, Git shows no changes for merges, and what was added in one is missed.
    commits = f"--full-history --diff-merges=first-parent {'--all' if every_branch else 'HEAD'}"
    with tempfile.TemporaryDirectory() as temporary:
        report = Path(temporary, "report.json")
        result = _run(
            [
                "gitleaks",
                "git",
                f"--config={GITLEAKS_CONFIG}",
                f"--log-opts={commits}",
                # Exceptions belong in the config file, not in a comment next to the secret.
                "--ignore-gitleaks-allow",
                "--redact",
                "--no-banner",
                "--log-level=error",
                "--exit-code=0",
                "--report-format=json",
                f"--report-path={report}",
                str(folder.resolve()),
            ],
            # It would also read a .gitleaksignore in the folder it is started from.
            Path(temporary),
        )
        # When Git fails, gitleaks only logs it and reports that all is well.
        if result.returncode or result.stderr.strip() or not report.exists():
            raise ScanFailed(f"gitleaks failed:\n{result.stderr}")
        leaks = json.loads(report.read_text(encoding="utf-8"))
    return [
        Finding(
            frozenset({leak["RuleID"]}),
            leak["File"],
            f"{leak['File']}:{leak['StartLine']}: {leak['RuleID']} in commit {leak['Commit'][:12]}",
        )
        for leak in leaks
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    scans = parser.add_subparsers(dest="scan", required=True)
    python = scans.add_parser("python", help="audit installed Python packages")
    python.add_argument("folder", type=Path, help="the site-packages folder")
    npm = scans.add_parser("npm", help="audit the window's lock file")
    npm.add_argument("folder", type=Path, nargs="?", default=REPOSITORY / "app")
    codeql = scans.add_parser("codeql", help="check the results of a CodeQL run")
    codeql.add_argument("folder", type=Path, help="the folder with the SARIF files")
    secrets = scans.add_parser("secrets", help="look for secrets in the commit history")
    secrets.add_argument("--all", action="store_true", help="scan every branch, not only this one")
    options = parser.parse_args()

    try:
        if options.scan == "secrets":
            # Exceptions for secrets are in .gitleaks.toml, which can describe them more exactly.
            return 0 if judge(secret_findings(REPOSITORY, options.all), []) else 1
        find = {"python": python_findings, "npm": npm_findings, "codeql": codeql_findings}
        exceptions = read_exceptions(options.scan)
        return 0 if judge(find[options.scan](options.folder), exceptions) else 1
    except ScanFailed as error:
        print(f"The scan didn't work: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
