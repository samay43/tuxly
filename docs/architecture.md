# Architecture

🚧 This describes the planned design. So far the desktop window, the local server, the tools, the backend interface and the Claude Agent SDK backend exist. In the diagram, dashed boxes are not built yet.

```mermaid
flowchart TD
    window["Desktop window<br/>Tauri + React"]
    subgraph brain["Python brain (local service)"]
        cli["tuxly ask"]
        server["FastAPI server<br/>tuxly serve"]
        guard["Token and origin check"]
        tools["Tools<br/>defined once"]
        interface["Backend interface"]
        memory[("Memory (SQLite)<br/>profile, notes, preferences")]
        db[("SQLite<br/>chat history, activity")]
    end
    ollama["Ollama<br/>offline"]
    sdk["Claude Agent SDK<br/>online, development"]
    api["Claude API<br/>online, user's own key"]
    system["Linux system"]
    helper["Root helper<br/>started by pkexec"]

    window <-->|"WebSocket: chat events<br/>REST: system info"| guard
    guard <--> server
    server --> db
    server <-->|"question / events"| interface
    cli <-->|"question / events"| interface
    server -->|"system info, no model"| tools
    interface -->|"tool requests"| tools
    tools --> system
    tools <--> memory
    tools -->|"approved changes only"| helper
    helper --> system
    interface <--> ollama
    interface <--> sdk
    interface <--> api

    classDef planned stroke-dasharray: 5 5
    class db,ollama,api planned
```

## The parts

**Desktop window (`app/`).** Shows the chat, a system overview and the checks that ran. It starts `tuxly serve` when it opens, reads the address and token from its first line, and asks `/health` every few seconds whether it is still running. The kernel stops the brain when the window goes away. For now the brain runs from its virtual environment in this repository; bundling it as a Tauri sidecar comes later. Chat history will be shown once it is stored.

**Brain (`brain/`).** Runs the agent. It receives messages from the window, asks a model what to do, runs tools and streams the answer back. The connection stays on `localhost` and also carries approval requests and answers.

**Tools.** Functions that inspect the system and, later, change it. Most do one job. `run_readonly` runs any command from `allowlist.yaml`, a reviewed list that says exactly which arguments each command may have.

**Model backends.** Ollama runs a local model with no internet. The Claude backends provide a stronger model when the machine is online.

**Memory.** Tuxly's own SQLite file, `~/.local/share/tuxly/memory.db`, readable only by the user. It holds a profile of the computer, notes about past problems, and preferences. The model reads and adds to it through tools, but can't delete anything. The profile only has facts that rarely change, and is checked again after a distribution upgrade or 30 days. Current state is never remembered.

**Storage.** Chat history and activity will be kept in a local SQLite database too.

## Talking to the brain

`tuxly serve` starts the server and prints one line of JSON when it is ready to accept connections:

```json
{"event": "ready", "host": "127.0.0.1", "port": 43283, "token": "..."}
```

| Address | What it does |
|---|---|
| `GET /health` | Says that the server is up, with its version |
| `GET /system` | Reads system details directly, without a model, and returns them as data |
| `WebSocket /chat` | Answers questions, with events as they happen |

### System details

`GET /system` returns:

```json
{
  "distribution": {"name": "Fedora Linux", "version": "45"},
  "kernel": "7.3.8-300.fc45.x86_64",
  "cpu": {"model": "AMD Ryzen 7 7840HS", "threads": 16},
  "memory": {"total_bytes": 15992430592, "used_bytes": 4499136512},
  "filesystems": [
    {
      "mount_point": "/",
      "device": "/dev/nvme0n1p6",
      "type": "ext4",
      "total_bytes": 76818534400,
      "used_bytes": 54042734592,
      "available_bytes": 18826813440,
      "used_percent": 75
    }
  ]
}
```

A detail that can't be read is `null`. `used_percent` is the number `df` shows. It leaves out the space reserved for root, so it can be higher than used divided by total. On Btrfs, `/` and `/home` often share one `device` and show the same numbers, so don't add them together.

### Chat messages

Every message is a JSON object with a `type`. The window sends two kinds:

| Type | Fields | Meaning |
|---|---|---|
| `ask` | `question` | Ask a question |
| `stop` | | Cancel the current answer. Ignored if there is none. |

The brain sends:

| Type | Fields | Meaning |
|---|---|---|
| `text` | `text` | The next piece of text |
| `tool_start` | `id`, `name`, `label` | A tool was requested. `label` is meant for people. |
| `tool_end` | `id`, `name`, `label`, `duration_ms`, `is_error` | The tool with the same `id` has finished |
| `done` | `answer` | The answer is complete |
| `error` | `message` | The answer failed. The message says what to do. |
| `stopped` | | The answer was cancelled |
| `rejected` | `message` | The last message was not accepted. A running answer continues. |

Each accepted question ends with exactly one `done`, `error` or `stopped`. A connection answers one question at a time, and each question is answered on its own, without the earlier ones.

The model sometimes says something before it uses a tool, such as "Let me check". That arrives as `text` too. `answer` in `done` leaves it out, so use that as the final version.

A full exchange, where `→` is sent by the window and `←` by the brain:

```text
→ {"type": "ask", "question": "how full are my disks?"}
← {"type": "tool_start", "id": "toolu_01", "name": "disk_usage", "label": "checking disk usage"}
← {"type": "tool_end", "id": "toolu_01", "name": "disk_usage", "label": "checking disk usage", "duration_ms": 34, "is_error": false}
← {"type": "text", "text": "Your system disk is "}
← {"type": "text", "text": "75% full."}
← {"type": "done", "answer": "Your system disk is 75% full."}
```

### Protection

- **This computer only.** The server listens on `127.0.0.1`, so other devices can't reach it.
- **Token.** Each start creates a new random token, and every request needs it. REST requests send it as `Authorization: Bearer <token>`. The WebSocket also accepts `?token=<token>`, because browser code can't set headers there. Requests are not logged, so the token doesn't end up in a log.
- **Origin.** Browsers say which page a request comes from. Only the Tauri window's origins are accepted: `tauri://localhost`, and `http://localhost:1420` in development. Programs that send no origin only need the token.

Other programs running as the same user are not kept out, because they could read the token from the process that started the server.

## Making a change

1. The model asks for a change with a tool such as `change_service`. It can only ask.
2. The tool checks the request and describes the change: the exact command, what it does and its risk. Tuxly writes this, not the model. Only the reason comes from the model, and it is labelled.
3. Tuxly asks the user. Only a clear yes counts. No, no answer, a closed program, or nobody to ask all mean that nothing happens. The server has no way to ask yet, so through it nothing can be changed.
4. If the change needs root, Tuxly starts a small helper with `pkexec`. The system asks for the password in its own prompt.
5. The helper checks the request again, makes the change and reports back.

The helper is the only part that runs as root. It doesn't trust Tuxly, because any program of the same user could start it. It accepts a few structured actions and never a command:

| Action | Limits |
|---|---|
| Install or remove packages | Exact names from the configured repositories. No files, web addresses, groups or patterns. |
| Start, stop, restart, enable or disable a service | Services, sockets and timers only. Not the ones that open a root shell or turn the computer off. |
| Write a file | `/etc/hosts`, `/etc/default/grub`, and files in `NetworkManager/conf.d` and `systemd/logind.conf.d`. The content is checked, the old version is backed up, and nothing is written if the file changed since it was shown. |
| Rebuild the boot menu, reload systemd | No options |

Files that could start programs as root, such as systemd units, udev rules or `sudoers`, can't be written. So far only the service action has a tool that uses it.

## Design rules

**One brain, many backends.** Tools are defined once, and every backend uses the same ones. A backend only translates between the brain and a model, so it must not contain tool logic. This keeps behaviour the same online and offline.

**Ask before every change.** Tools only read the system, apart from Tuxly's own memory. The few that change something can't run without the user's approval.

**Allowed, not filtered.** A command runs only if the list accounts for every one of its arguments. Nothing goes through a shell, and nothing on the list runs as root. Output is limited in time and length, and text that looks like a secret is hidden before a model sees it.

**No password handling.** Root changes go through the system's own password prompt (polkit / `pkexec`). Tuxly never sees or stores the password.
