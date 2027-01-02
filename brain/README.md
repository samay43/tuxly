# Tuxly brain

The Python side of Tuxly. It holds the tools and the model backends, and provides the `tuxly ask`, `tuxly chat`, `tuxly serve` and `tuxly memory` commands.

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
- `src/tuxly_brain/server.py`: the local server for the desktop window
- `src/tuxly_brain/settings.py`: what the user chose, such as beginner or expert mode
- `src/tuxly_brain/chat_store.py`: the file with the saved chats
- `src/tuxly_brain/chat_events.py`: what a saved event must look like
- `src/tuxly_brain/chat_history.py`: saves chats while they happen, and tells the model what was said in a reopened one
- `src/tuxly_brain/tools/`: the tools, the registry that lists them, and Tuxly's memory
- `src/tuxly_brain/backends/`: the backend interface, the conversation of a chat, and the backends: `agent_sdk.py` (online) and `ollama.py` (offline)
- `src/tuxly_brain/tools/alternatives.yaml`: Linux alternatives to Windows apps, with the rules for adding one
- `src/tuxly_brain/tools/plans.py`: carries out several changes as one plan
- `src/tuxly_brain/tools/activity_log.py`: keeps what Tuxly asked to change, and what came of it
- `src/tuxly_brain/activity.py`: shows and exports that log, in the terminal and for the window
- `src/tuxly_brain/tools/undo.py`: undoes the change of a config file that is in that log
- `src/tuxly_brain/terminal.py`: asks for approval in the terminal, and shows how far a plan is
- `src/tuxly_brain/backends/claude_api.py`: the online backend for the user's own API key, which `claude_key.py` finds
- `helper/`: the program that makes changes and reads the health of disks as root, and its polkit policy
- `src/tuxly_brain/prompts/`: the system prompt, with one part for single questions and one for chats
- `tests/`: the tests, which run no system commands and call no model
- `evals/`: compares offline models on made-up problems. It needs a running Ollama, so CI doesn't run it.
- `distro_tests/`: checks that run the real read-only commands [in a Fedora or Ubuntu container](../CONTRIBUTING.md#tests-on-fedora-and-ubuntu)

## Trying the server

Start it in one terminal:

```bash
tuxly serve --port 8765
```

It prints one line with the port and a token, which is new on every start. In a second terminal, with the virtual environment active, paste the token:

```bash
TOKEN="paste the token here"
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/system
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/activity
websockets "ws://127.0.0.1:8765/chat?token=$TOKEN"
```

The last command opens a chat. Type a message and press Enter:

```json
{"type": "ask", "question": "how full are my disks?"}
```

If the model wants to change something, you get an `approval` message. Nothing happens until you answer it with its ID, `{"type": "decision", "id": "...", "approved": false}`.

Follow-up questions on the same connection see the earlier ones. Send `{"type": "stop"}` to cancel an answer, and press Ctrl+D to leave. The [message format](../docs/architecture.md#talking-to-the-brain) lists every message.

## Testing with a separate memory

Set `XDG_DATA_HOME` to a temporary folder to keep your own memory, chats and activity log out of it:

```bash
XDG_DATA_HOME=$(mktemp -d) tuxly ask "which Wi-Fi chip do I have?"
```

## Testing the offline model

`tuxly ask --offline` needs Ollama and a model, see [Offline use](../docs/offline.md). To compare models with Tuxly's real prompt and tools, on a made-up computer where nothing is read or changed:

```bash
python evals/offline_model.py qwen3.5:4b --runs 3
```

The **Offline model** workflow does the same on GitHub's runners, and also checks that Tuxly answers without any network. Start it by hand from the Actions tab.

## Setting up changes that need root

Without this step, Tuxly can still look at everything, but changes fail with a message that says so.

Tuxly itself never runs as root. A small separate program does, `helper/tuxly_helper.py`. Read it before you install it. Then run these two commands from this folder. They copy the program and its policy to places that only root can change:

```bash
sudo install -D -o root -g root -m 755 helper/tuxly_helper.py /usr/local/libexec/tuxly-helper
sudo install -o root -g root -m 644 helper/io.github.samay43.tuxly.policy /usr/share/polkit-1/actions/
```

Run them again whenever the files in `helper/` change. Tuxly says so when the helper is too old. The current one is version 4. Updates and cleanup need it, and it installs and removes only the packages that the card showed. To try it:

```bash
tuxly ask "restart the Bluetooth service"
```

Answer `y`, and the system shows its own password prompt. It remembers the password for a few minutes, but only for that run of Tuxly, and Tuxly still asks before every change.

Every request is written to the system log, which you can read with `journalctl -t tuxly-helper`. Old versions of files are kept in `/var/backups/tuxly` for 100 days.

To remove it:

```bash
sudo rm /usr/local/libexec/tuxly-helper /usr/share/polkit-1/actions/io.github.samay43.tuxly.policy
```

## Adding a tool

1. Create a module in `tools/` with a function that returns text, and a `TOOL` that describes it.
2. Run commands only through `run_command`, with a fixed argument list. Validate every input and raise `ToolInputError` for bad ones.
3. Add it to `TOOLS` in `tools/__init__.py`. Every backend then offers it automatically.

Often no new tool is needed. The `run_readonly` tool runs any command listed in `tools/allowlist.yaml`, and the notes at the top of that file explain the format. Only add forms that can't change the system, and add the dangerous forms of the same command to the refused ones in `tests/test_run_readonly.py`.

A tool that changes something is a `ChangeTool`. Its `plan` function checks the arguments and returns a `Change` with the exact command, an explanation and a risk, without doing anything. Tuxly writes these texts itself, so the model can't describe a change as something else. `use_tool` asks the user, makes the change, and notes both in the activity log. Its `effect` function says what the change leads to and how to undo it, which the user sees before they decide. Set `log_details` only if `details` can never have the content of a file in them, or they would be saved. For commands that run as the user, `commands_change` in `tools/changing.py` makes sure that what is shown is what runs. If it needs root, add an action to the helper too, and check everything there again.

To let plans use it, also give it an `effect`, a function that takes the same arguments without the reason. It returns an `Effect`: what should be true afterwards, a check that really looks at that, and how to undo it. Don't trust an exit code or a tool that returned no error, and add a case to `tests/test_plans.py` where the check fails. It is made again right after the yes, so it must only look and never change anything. If the tool stops before it did anything, raise `NothingDone`. If the change could keep the computer from starting, set `needs_backup` and provide a `backup`. The [part about plans](../docs/architecture.md#plans) explains the rest.

See [the architecture overview](../docs/architecture.md) for how the brain fits into the rest of Tuxly.
