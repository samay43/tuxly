# Tuxly brain

The Python side of Tuxly. It holds the tools and the model backends, and provides the `tuxly ask` command. 🚧 The local server that the desktop window connects to is still to come.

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

- `src/tuxly_brain/cli.py`: the `tuxly` command
- `src/tuxly_brain/tools/`: the read-only tools and the registry that lists them
- `src/tuxly_brain/backends/`: the backend interface, and the one backend that exists so far
- `src/tuxly_brain/prompts/`: the system prompt
- `tests/`: the tests, which run no system commands and call no model

## Adding a tool

1. Create a module in `tools/` with a function that returns text, and a `TOOL` that describes it.
2. Run commands only through `run_command`, with a fixed argument list. Validate every input and raise `ToolInputError` for bad ones.
3. Add it to `TOOLS` in `tools/__init__.py`. Every backend then offers it automatically.

See [the architecture overview](../docs/architecture.md) for how the brain fits into the rest of Tuxly.
