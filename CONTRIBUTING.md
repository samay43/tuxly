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
- **A vulnerable dependency:** update it. For a Python package that another one brings in, raise the lower limit in `brain/pyproject.toml`. For npm, try `npm audit fix` in `app/`, or `overrides` in `package.json`.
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

## Ground rules for code

- **Nothing changes without approval.** A tool that changes something must be a `ChangeTool`, so that the user sees the exact change and says yes first.
- **Tools are defined once.** Model backends must not contain tool logic. See [the architecture overview](docs/architecture.md).
- **No secrets in the repository.** Read keys from environment variables or settings, and never commit `.env`.
