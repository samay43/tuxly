# Tuxly brain

The Python side of Tuxly. It will hold the agent loop, the tools, the model backends and the local server that the desktop window connects to.

🚧 **Only the package skeleton exists so far.** There is no agent logic yet.

## Development setup

You need Python 3.11 or newer. From this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run the checks:

```bash
ruff check .
pytest
```

## Layout

- `src/tuxly_brain/`: the package
- `tests/`: the tests

See [the architecture overview](../docs/architecture.md) for how the brain fits into the rest of Tuxly.
