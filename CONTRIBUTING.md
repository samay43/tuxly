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

The ordinary tests use sample output, so they can't show that a command works the same everywhere. On every pull request, the `distro-tests` jobs therefore start a Fedora and an Ubuntu container and run two things in each:

1. All the ordinary tests, with the distribution's own Python.
2. The checks in `brain/distro_tests/`, which run Tuxly's real read-only commands: every form in `allowlist.yaml`, every read-only tool, and the previews of `dnf` and `apt-get`. They fail if a program or an option is missing, and at the end they check that no package and no system file has changed.

| Container | What `latest` means | In December 2026 |
|---|---|---|
| `fedora:latest` | The newest stable release | Fedora 45, Python 3.15 |
| `ubuntu:latest` | The newest long-term support (LTS) release | Ubuntu 26.04 LTS, Python 3.14 |

`latest` moves to a new release by itself. A job can then fail without a change in this repository, which is how we learn that a command has changed. Older releases, Ubuntu's releases between two LTS ones, and Debian are not tested.

To run the same thing on your computer, use [Podman](https://podman.io/) from the repository's folder. **Have at least 3 GB of free disk space for each**, and run them one after the other. `--rm` frees it again, apart from the images (up to 200 MB each), which `podman rmi fedora:latest ubuntu:latest` removes. The repository is mounted read-only:

```bash
podman run --rm --security-opt label=disable -v "$PWD:/src:ro" fedora:latest /src/scripts/distro-tests.sh
podman run --rm --security-opt label=disable -v "$PWD:/src:ro" ubuntu:latest /src/scripts/distro-tests.sh
```

If you don't have the space, let the pull request run them. An ordinary `pytest` never does.

If you use a new command in Tuxly, add its package for both distributions to `scripts/distro-tests.sh`. If it can't work in a container, for example because it needs systemd or hardware, add exactly how it fails, and why, to `brain/distro_tests/expectations.py`. It still runs, and any other error fails the job. Nothing in there is skipped.

## Ground rules for code

- **Nothing changes without approval.** A tool that changes something must be a `ChangeTool`, so that the user sees the exact change and says yes first.
- **Tools are defined once.** Model backends must not contain tool logic. See [the architecture overview](docs/architecture.md).
- **No secrets in the repository.** Read keys from environment variables or settings, and never commit `.env`.
