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

## Ground rules for code

- **Nothing changes without approval.** A tool that changes something must be a `ChangeTool`, so that the user sees the exact change and says yes first.
- **Tools are defined once.** Model backends must not contain tool logic. See [the architecture overview](docs/architecture.md).
- **No secrets in the repository.** Read keys from environment variables or settings, and never commit `.env`.
