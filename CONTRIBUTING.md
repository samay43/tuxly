# Contributing to Tuxly

Thanks for your interest. Tuxly is at a very early stage, so please open an issue or a [discussion](https://github.com/samay43/tuxly/discussions) before starting anything large.

By taking part, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Setup

You need Git and Python 3.11 or newer. Fork the repository, then:

```bash
git clone https://github.com/<your-username>/tuxly.git
cd tuxly/brain
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

To work on the desktop window as well, follow [the app's README](app/README.md).

Optionally, install the pre-commit hooks, which lint and format your changes on each commit:

```bash
pip install pre-commit
pre-commit install
```

## Branches

Use one branch per task, named after the type of change:

- `feat/short-description`
- `fix/short-description`
- `docs/short-description`
- `chore/short-description`

## Commits

Keep commits small and use [Conventional Commits](https://www.conventionalcommits.org/):

```text
feat: add disk usage tool
fix: handle missing network adapter
docs: explain backend interface
```

## Pull requests

1. Run `ruff check .` and `pytest` in `brain/`, and `npm run lint`, `npm test` and `npm run build` in `app/`. All must pass.
2. Open a pull request against `main` and fill in the template.
3. Keep it to one change. Smaller pull requests are easier to review.
4. CI must be green before merging.

## Tests on Fedora and Ubuntu

The ordinary tests use sample output, so they can't show that a command works the same everywhere. On every pull request, the `distro-tests` jobs therefore start a Fedora and an Ubuntu container and run four things in each:

1. All the ordinary tests, with the distribution's own Python.
2. The checks in `brain/distro_tests/`, which run Tuxly's real read-only commands: every form in `allowlist.yaml`, every read-only tool, and the previews of `dnf` and `apt-get`. They fail if a program or an option is missing. Commands that would change something don't run: their options are looked up in the command's help. At the end, the list of packages and the files in `/boot`, `/etc`, `/opt`, `/usr` and the package managers' folders in `/var/lib` must be the same as before. Services, `/home` and the rest of `/var` are not compared.
3. The commands in [`docs/guide/`](docs/guide/README.md), with `scripts/guide_commands.py`. They really install and remove small packages.
4. Updates and cleanup, which come last, because they really change the container. `brain/distro_tests/real_changes.py` lets the root helper update it, install made-up kernels and remove an old one of them, and shrink real logs. `brain/distro_tests/real_flatpaks.py` updates and removes Flatpaks from a tiny repository that it makes itself.

A third job does only the last of these in a Debian container.

| Container | What `latest` means | In December 2026 |
|---|---|---|
| `fedora:latest` | The newest stable release | Fedora 45, Python 3.15 |
| `ubuntu:latest` | The newest long-term support (LTS) release | Ubuntu 26.04 LTS, Python 3.14 |
| `debian:latest` | The newest stable release, only for updates and cleanup | Debian 13, Python 3.13 |

`latest` moves to a new release by itself. A job can then fail without a change in this repository, which is how we learn that a command has changed. Older releases and Ubuntu's releases between two LTS ones are not tested, and the other commands are not tested on Debian.

To run the same thing on your computer, use a new container of [Podman](https://podman.io/) from the repository's folder. **Have at least 3 GB of free disk space for each**, and run them one after the other. `--rm` frees it again, apart from the images (up to 200 MB each), which `podman rmi fedora:latest ubuntu:latest` removes. The repository is mounted read-only:

```bash
podman run --rm --security-opt label=disable -v "$PWD:/src:ro" fedora:latest /src/scripts/distro-tests.sh
podman run --rm --security-opt label=disable -v "$PWD:/src:ro" ubuntu:latest /src/scripts/distro-tests.sh
```

Never run the script in a Toolbx or Distrobox container. Those are kept, and share your home folder, so it refuses to start there. If you don't have the space, let the pull request run them. An ordinary `pytest` never does.

When you add something to Tuxly:

- **A new command:** add its package for both distributions to `scripts/distro-tests.sh`.
- **A new read-only tool:** add what to ask it to `CASES` in `test_commands.py`. New entries in `allowlist.yaml` are covered by themselves.
- **A new tool that changes something:** add an example to `CHANGE_TOOLS` in `test_changes.py`, together with the test that runs what it looks up before asking. If it uses a new command, add how to get that command's help to `CHANGE_HELP` in `expectations.py`. If it can be a step of a plan, also add it to `PLANNED` in `test_effects.py`, which runs what `effect`, `check` and `undo_now` look up.
- **A new fix for hardware:** add an example to `FIXES` in `tests/fake_hardware.py`. `test_hardware_fixes.py` looks up its words. It also makes the fixes for sound and displays for real, with a sound server and a GNOME desktop without a screen that are started only for the test.
- **A command that can't work in a container**, for example because it needs systemd or hardware: add exactly how it fails, and why, to `EXPECTED` in `expectations.py`. It still runs, and any other error fails the job. Nothing is skipped.

A test fails if you forget one of these.

### Commands in the guide

`scripts/guide_commands.py` takes the commands out of the chapters and runs them from top to bottom, one shell for each chapter. It finds them in two places:

- every line of a ` ```bash ` block
- in tables, every cell that is only `code`, in the columns **Fedora**, **Ubuntu and Debian** and **Linux command**

So put each command on one line, and use ` ```text ` for everything that is not a command. Blocks and tables must start at the left edge, and a new column name has to be added to the script. Anything else stops it, so that no command is skipped silently. A command that is only mentioned in a sentence isn't run. A test looks for those, but only finds programs that the guide also uses in a block or table. If one can't run in a container, add it to `NOT_RUN` with the reason. If it only works a little differently there, or would download a lot, add it to `RUN_INSTEAD`. The log lists both. The Debian side is only run on Ubuntu.

**Review a change to a chapter like a change to a script.** Its commands really run, and in the container `sudo` gives them root without a password.

## Security scans

Every pull request, every push to `main` and a weekly run check four things. They are in [`security.yml`](.github/workflows/security.yml), and any finding without an exception fails its check.

| Check | What it looks at | What fails |
|---|---|---|
| CodeQL | All of the Python, TypeScript, Rust and workflow code, not only what a pull request changes | Every finding of the `security-extended` rules |
| Dependencies (Python) | What `brain/pyproject.toml` installs today, with the `dev` extra | Every known vulnerability |
| Dependencies (npm) | `app/package-lock.json` | Every known vulnerability in what ships in the window, and high or critical ones in development tools |
| Secrets (gitleaks) | All commits, also secrets that were removed again later | Every secret it recognises |

What they don't cover:

- **Rust dependencies.** Nothing checks `app/src-tauri/Cargo.lock` for known vulnerabilities yet.
- **Some files for secrets.** gitleaks skips binary files, and by default also files that are usually generated or not text, such as `package-lock.json`, `node_modules`, pictures, fonts and PDFs. Look at those yourself before committing them.
- **What a model asks for.** CodeQL follows data from the network, but doesn't know that a tool's input comes from a model and can't be trusted either. Reviewing a new tool is still needed.

A check can start failing without a change from you, when a new vulnerability is published. Then the fix belongs in its own pull request.

### When a check fails

The end of the job's log lists the findings. Look at each one before deciding:

- **A secret:** if it is real, revoke it at the service first. It is public from the moment it is pushed, and deleting it in a later commit doesn't help. Then tell the maintainer, privately as described in [SECURITY.md](SECURITY.md) if it isn't yours. If it is only in your own branch, remove it from the commits as well.
- **A vulnerable dependency:** update it. For a Python package that another one brings in, raise the lower limit in `brain/pyproject.toml`. The packaged app uses the exact versions in `brain/requirements-bundle.txt`, so change it there too. For npm, try `npm audit fix` in `app/`, or `overrides` in `package.json`.
- **A CodeQL finding:** follow the data it describes. If an attacker, a web page or a model could control it, fix it and add a test. If you found a vulnerability that is already on `main`, report it privately instead of explaining it in a pull request.

### False positives and accepted findings

If a finding is wrong, or can't do harm in Tuxly, add an exception with a reason that someone else can check. "False positive" alone is not a reason.

- For dependencies and CodeQL: [`scripts/security/exceptions.toml`](scripts/security/exceptions.toml). An exception covers one advisory in one package, or one CodeQL finding on one line of code. If the same line is found twice, each needs its own entry.
- For secrets: [`.gitleaks.toml`](.gitleaks.toml). Allow the exact text in the exact file, never a whole folder or rule. Comments such as `gitleaks:allow` are ignored on purpose, and a `.gitleaksignore` file makes the check fail, because neither needs a reason. Tests that need something like a secret can put it together while they run, and then need no exception.

CodeQL's findings are also in the repository's **Security** tab. After merging an exception, the maintainer dismisses the alert there with the same reason. Dismissing it only there doesn't make the check pass.

The log says when an exception isn't used. Remove it if that is also so in the job for its language, because every CodeQL job reads the same list.

### Running the scans yourself

From the root of the repository, with Python 3.11 or newer:

```bash
# Needs gitleaks: https://github.com/gitleaks/gitleaks/releases
python3 scripts/security/check.py secrets

# Needs npm
python3 scripts/security/check.py npm

# Needs pip-audit, for example from: pipx install pip-audit
python3 scripts/security/check.py python brain/.venv/lib/python3*/site-packages
```

The last one also looks at `pip` itself, which the check in CI leaves out. If only `pip` is reported, update it in your environment.

CodeQL is a large download, so it is easier to let the pull request run it. With the [CodeQL CLI](https://docs.github.com/en/code-security/codeql-cli) installed:

```bash
codeql database create /tmp/tuxly-codeql --language=python --build-mode=none
mkdir -p /tmp/tuxly-results
codeql database analyze /tmp/tuxly-codeql --download --format=sarif-latest \
  --output=/tmp/tuxly-results/python.sarif \
  codeql/python-queries:codeql-suites/python-security-extended.qls
python3 scripts/security/check.py codeql /tmp/tuxly-results
```

`python3 scripts/security/test_check.py` shows that the scans still catch something. It makes up a secret and vulnerable packages in a temporary folder. Each job runs its part of it first.

## App alternatives

[`alternatives.yaml`](brain/src/tuxly_brain/tools/alternatives.yaml) lists what to use on Linux instead of common Windows apps. The rules for an entry are at its top. When the list changes, and once a week, [`alternatives.yml`](.github/workflows/alternatives.yml) looks up every ID on Flathub, in the newest stable Fedora and in the newest Ubuntu LTS. To run the same, with the brain's virtual environment active:

```bash
python scripts/alternatives/check.py
```

| Result | What it means |
|---|---|
| `WRONG` | The named entry has a package that doesn't exist, that Flathub no longer updates, that only fetches a snap, or that has the wrong `verified`. Look up the right one, or remove it. Don't take a similar name without checking what it is. |
| `NO ANSWER` | A website didn't answer, or not in a way that makes sense. This says nothing about the packages, but the check fails, because they weren't all looked up. Run it again later. |

Don't make this a required check: it doesn't run on pull requests that leave the list alone, and those could then never be merged.

It can't tell whether an ID belongs to the app that the entry means. Check that yourself. For Fedora, it also finds packages that are only in the testing repository.

## Ground rules for code

- **Nothing changes without approval.** A tool that changes something must be a `ChangeTool`, so that the user sees the exact change and says yes first.
- **Tools are defined once.** Model backends must not contain tool logic. See [the architecture overview](docs/architecture.md).
- **No secrets in the repository.** Read keys from environment variables or settings, and never commit `.env`.
