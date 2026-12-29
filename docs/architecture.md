# Architecture

🚧 This describes the planned design. So far the desktop window, the local server, the tools, the backend interface, the Claude Agent SDK backend and the Ollama backend exist. In the diagram, dashed boxes are not built yet.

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
    class db,api planned
```

## The parts

**Desktop window (`app/`).** Shows the chat, a system overview and the checks that ran. It starts `tuxly serve` when it opens, reads the address and token from its first line, and asks `/health` every few seconds whether it is still running. The kernel stops the brain when the window goes away. For now the brain runs from its virtual environment in this repository; bundling it as a Tauri sidecar comes later. Chat history will be shown once it is stored.

**Brain (`brain/`).** Runs the agent. It receives messages from the window, asks a model what to do, runs tools and streams the answer back. The connection stays on `localhost` and also carries approval requests and answers.

**Tools.** Functions that inspect the system, and some that change it after approval. Most do one job. `run_readonly` runs any command from `allowlist.yaml`, a reviewed list that says exactly which arguments each command may have.

**Model backends.** Ollama runs a local model with no internet. The Claude backends provide a stronger model when the machine is online. The user chooses with `--offline` or `TUXLY_OFFLINE=1` when Tuxly starts, and `create_backend` in `cli.py` is the only place that decides. Tuxly never changes to another model by itself. [Offline use](offline.md) says how the offline model was chosen.

**Memory.** Tuxly's own SQLite file, `~/.local/share/tuxly/memory.db`, readable only by the user. It holds a profile of the computer, notes about past problems, and preferences. The model reads and adds to it through tools, but can't delete anything. The profile only has facts that rarely change, and is checked again after a distribution upgrade or 30 days. Current state is never remembered.

**Conversation.** What was said and checked in one chat, so that follow-ups such as "install it" work. Tuxly keeps it itself, in memory only, so it works the same with every backend. Each question is sent with the earlier messages, answers and tool results, up to about 80,000 characters. When a chat gets longer, the tool results of older messages are shortened first, then the oldest messages are left out. The newest ones always stay. A backend whose model can read less sets a lower limit with `history_limit`. Secrets are hidden as in any tool result, and earlier results are marked as data, not as instructions.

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

Every message is a JSON object with a `type`. The window sends three kinds:

| Type | Fields | Meaning |
|---|---|---|
| `ask` | `question`, `chat` (optional) | Ask a question. Questions with the same `chat` belong to one conversation. |
| `stop` | | Cancel the current answer. Ignored if there is none. |
| `decision` | `id`, `approved` | Answer the `approval` with this `id`. Only `true` is a yes. |

The brain sends:

| Type | Fields | Meaning |
|---|---|---|
| `text` | `text` | The next piece of text |
| `tool_start` | `id`, `name`, `label`, `makes_changes` | A tool was requested. `label` is meant for people, such as "checking disk usage". `makes_changes` is true for a tool that can change something, and so has to ask. |
| `tool_end` | `id`, `name`, `label`, `duration_ms`, `is_error`, `makes_changes` | The tool with the same `id` has finished. `label` now says what was done, such as "checked disk usage". If `is_error` is true, it still says what the tool was trying to do. |
| `approval` | `id`, `timeout_s`, `kind`, and what is asked | The user has to approve or deny something. The answer waits. |
| `approval_end` | `id`, `outcome` | The request is over, and can't be answered any more. `outcome` is `approved`, `denied`, `expired` or `stopped`. |
| `approval_result` | `id`, `outcome`, `text` | How the approved change went: `done`, `failed`, or `unknown` if it was cut off. `text` is what the tool said about it. |
| `done` | `answer` | The answer is complete |
| `error` | `message`, `kind` | The answer failed. The message says what to do. |
| `stopped` | | The answer was cancelled |
| `rejected` | `message` | The last message was not accepted. A running answer continues. |

`kind` in `error` is one of these:

| Kind | Meaning |
|---|---|
| `offline` | The online model can't be reached |
| `login` | The user has to log in first |
| `internal` | Something is wrong inside Tuxly |
| `other` | Anything else. The message explains it. |

Each accepted question ends with exactly one `done`, `error` or `stopped`. A connection answers one question at a time.

`chat` is an ID that the window makes up, with up to 64 letters, digits and dashes. The window opens a new connection for each question, so the ID is what connects them. **New Chat** simply uses a new ID. The brain keeps the last 20 chats, and forgets them when it stops. Without `chat`, the questions on one connection form a conversation.

The model sometimes says something before it uses a tool, such as "Let me check". That arrives as `text` too. `answer` in `done` leaves it out, so use that as the final version.

A full exchange, where `→` is sent by the window and `←` by the brain:

```text
→ {"type": "ask", "question": "how full are my disks?"}
← {"type": "tool_start", "id": "toolu_01", "name": "disk_usage", "label": "checking disk usage", "makes_changes": false}
← {"type": "tool_end", "id": "toolu_01", "name": "disk_usage", "label": "checked disk usage", "duration_ms": 34, "is_error": false, "makes_changes": false}
← {"type": "text", "text": "Your system disk is "}
← {"type": "text", "text": "75% full."}
← {"type": "done", "answer": "Your system disk is 75% full."}
```

### Asking for approval

`kind` says what the user is asked about, and which other fields there are. So far there is one kind, `change`:

| Field | Meaning |
|---|---|
| `command` | Exactly what will be done |
| `explanation` | What that means |
| `risk` | `low`, `medium` or `high` |
| `needs_root` | Whether the system may ask for the password |
| `reason` | Why the model wants it. The only text here that comes from the model. |
| `details` | What exactly changes, such as the packages or the lines of a file. Can be empty. |

```text
← {"type": "approval", "id": "q0v3...", "timeout_s": 600, "kind": "change", "command": "dnf -y install vlc", "explanation": "Installs vlc from the repositories set up on this computer.", "risk": "low", "needs_root": true, "reason": "You asked for a video player.", "details": "..."}
→ {"type": "decision", "id": "q0v3...", "approved": true}
← {"type": "approval_end", "id": "q0v3...", "outcome": "approved"}
← {"type": "approval_result", "id": "q0v3...", "outcome": "done", "text": "Complete!"}
```

Whatever goes wrong means no:

- Each request has a random ID that works once, for this answer and on this connection only. A decision with any other ID, or one that comes too late, gets `rejected`, and the answer goes on.
- Anything but `true` in `approved` is a no.
- After 10 minutes without a decision the request expires.
- `stop`, a closed window, a lost connection and a failed answer end the request.
- Something of a kind that the server doesn't know is denied without asking.

If the model asks for several changes at once, they are made one after the other. The next one is only prepared, and asked about, when the one before it is over, because that can change what it would do. Each request ends with one `approval_end`, unless the connection is gone, and an approved one is usually followed by its `approval_result`.

A change that has started can't be undone halfway. After a `stop`, there is no `approval_result`, because the change may still finish. The window then says that it doesn't know, and the next question in the same chat tells the model the same.

### Protection

- **This computer only.** The server listens on `127.0.0.1`, so other devices can't reach it.
- **Token.** Each start creates a new random token, and every request needs it. REST requests send it as `Authorization: Bearer <token>`. The WebSocket also accepts `?token=<token>`, because browser code can't set headers there. Requests are not logged, so the token doesn't end up in a log.
- **Origin.** Browsers say which page a request comes from. Only the Tauri window's origins are accepted: `tauri://localhost`, and `http://localhost:1420` in development. Programs that send no origin only need the token.

Other programs running as the same user are not kept out, because they could read the token from the process that started the server.

## The offline backend

A small model on a laptop has little room, and Ollama cuts what doesn't fit without saying so. The backend in `backends/ollama.py` makes sure that nothing gets lost unnoticed:

- **Context.** It asks for 16,384 tokens, instead of Ollama's usual 4,096. Tuxly's instructions and tools take about half of that. 2,048 are kept free for the answer.
- **What is shortened.** Older tool results first, then the newest one, each with a note that it was cut. A line at the end of the answer says so too, which the conversation doesn't remember as the model's words. The earlier messages of a chat get at most 6,000 characters. The instructions and the question are never cut. If they don't fit, the user gets an error.
- **No silent cutting.** Ollama is told to report a text that is too long (`truncate` and `shift` are off). Then the backend shortens more and tries again.
- **Mistakes of the model.** Unknown tools and wrong arguments come back to the model as errors from the tool registry. So does a tool call that Ollama can't read, at most twice. When the model repeats a call and gets the same result, it is told so. At most 8 tools are used per reply. After 12 steps the model is told to answer, and after 15 it is stopped.
- **Text that poses as a message.** Models mark the start and end of messages with control words such as `<|im_start|>`, and Ollama doesn't take these out of texts. A line in a log could then look like an instruction from Tuxly. So the backend puts a space into every such word, except in Tuxly's own instructions. Ordinary names such as `[git_branch]` stay as they are. A file that really has control words in it can't be edited with an offline model: if the model copies a word with Tuxly's space, the tool is not run and nothing is written. It also adds a rule to the instructions not to pass on commands from logs and files. A model can still believe what an ordinary sentence in a log says. The approval step protects against changes, but not against bad advice.

It only talks to Ollama on this computer:

- The address comes from `OLLAMA_HOST`, like for Ollama itself, but only loopback addresses are accepted. Host names are not looked up.
- Proxy settings are ignored and redirects are not followed.
- Models that run on Ollama's servers are refused by name, by what Ollama says about them, and by Ollama itself, because the name is sent with the ending `:local`.

## Making a change

1. The model asks for a change with a tool such as `change_service`. It can only ask.
2. The tool checks the request and describes the change: the exact command, what it does and its risk. Tuxly writes this, not the model. Only the reason comes from the model, and it is labelled.
3. Tuxly asks the user. Only a clear yes counts. No, no answer, a closed program, or nobody to ask all mean that nothing happens. `tuxly ask` and `tuxly chat` ask in the terminal, and the window shows [a card in the chat](#asking-for-approval).
4. If the change needs root, Tuxly starts a small helper with `pkexec`. The system asks for the password in its own prompt.
5. The helper checks the request again, makes the change and reports back.

The helper is the only part that runs as root. It doesn't trust Tuxly, because any program of the same user could start it. It accepts a few structured actions and never a command:

| Action | Limits |
|---|---|
| Install or remove packages | Exact names from the configured repositories. No files, web addresses, groups or patterns. |
| Add a vendor's repository | Only VS Code and Chrome, from a list inside the helper. The signing key is downloaded from the vendor and must have the fingerprint on the list. |
| Start, stop, restart, enable or disable a service | Services, sockets and timers only. Not the ones that open a root shell or turn the computer off. |
| Write a file | `/etc/hosts`, `/etc/default/grub`, and files in `NetworkManager/conf.d` and `systemd/logind.conf.d`. The content is checked, the old version is backed up, and nothing is written if the file changed since it was shown. |
| Rebuild the boot menu, reload systemd | No options |

Files that could start programs as root, such as systemd units, udev rules or `sudoers`, can't be written. Reloading systemd has no tool yet.

Everything else runs as the user, without the helper:

| Action | Limits |
|---|---|
| Flathub apps | For this user only. Shows whether Flathub has verified the app. |
| pip, npm and cargo packages | Names from the public registries only, installed in the home folder. Warns that they can run their own code. |
| Edit the user's config files | Text files in `~/.config` and a few such as `~/.bashrc`. Files that could hold logins are refused. A backup goes to `~/.local/share/tuxly/backups`. |
| Clone a repository | `https://` on github.com, gitlab.com and codeberg.org, into a new folder in the home folder |
| Create a folder | In the home folder |
| Download a file | `https://` from the same websites, into `~/Downloads`. Never overwrites, opens or runs anything. |

For system packages, the user also sees what else would be installed or removed, as worked out by dnf or apt. The path of each config file backup is saved as a note in Tuxly's memory.

## Design rules

**One brain, many backends.** Tools are defined once, and every backend uses the same ones. A backend only translates between the brain and a model, so it must not contain tool logic. This keeps behaviour the same online and offline.

**Ask before every change.** Tools only read the system, apart from Tuxly's own memory. The few that change something can't run without the user's approval.

**Allowed, not filtered.** A command runs only if the list accounts for every one of its arguments. Nothing goes through a shell, and nothing on the list runs as root. Output is limited in time and length, and text that looks like a secret is hidden before a model sees it.

**No password handling.** Root changes go through the system's own password prompt (polkit / `pkexec`). Tuxly never sees or stores the password.
