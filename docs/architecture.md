# Architecture

🚧 This describes the planned design. So far the desktop window, the local server, the tools, the backend interface and the backends for the Claude Agent SDK, the Claude API and Ollama exist. In the diagram, dashed boxes are not built yet.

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
        db[("Chats (SQLite)<br/>questions, answers, cards")]
    end
    ollama["Ollama<br/>offline"]
    sdk["Claude Agent SDK<br/>online, development"]
    api["Claude API<br/>online, user's own key"]
    system["Linux system"]
    helper["Root helper<br/>started by pkexec"]

    window <-->|"WebSocket: chat events<br/>REST: system info, saved chats"| guard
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
```

## The parts

**Desktop window (`app/`).** Shows the chat, a system overview, the checks that ran, and the guide from `docs/guide/`, which is built in. It starts `tuxly serve` when it opens, reads the address and token from its first line, and asks `/health` every few seconds whether it is still running. The kernel stops the brain when the window goes away. For now the brain runs from its virtual environment in this repository; bundling it as a Tauri sidecar comes later. The saved chats are on the left.

**Brain (`brain/`).** Runs the agent. It receives messages from the window, asks a model what to do, runs tools and streams the answer back. The connection stays on `localhost` and also carries approval requests and answers.

**Tools.** Functions that inspect the system, and some that change it after approval. Most do one job. `run_readonly` runs any command from `allowlist.yaml`, a reviewed list that says exactly which arguments each command may have.

**App alternatives.** `alternatives.yaml` is a reviewed list of common Windows apps and what to use instead on Linux, with the exact IDs on Flathub, in Fedora and in Ubuntu. The rules for an entry are at its top. A list, because a model can remember a name that is wrong or belongs to other software. The `find_alternative` tool only reads it, and says so when an app is not listed. It installs nothing: the model uses `system_packages` or `flatpak_app` with the ID from the list, and those ask first.

**Model backends.** Ollama runs a local model with no internet. The Claude backends provide a stronger model when the machine is online. `create_backend` in `cli.py` knows them all, and [`switching.py`](#online-or-offline) chooses for each question. [Offline use](offline.md) says how the offline model was chosen.

**Memory.** Tuxly's own SQLite file, `~/.local/share/tuxly/memory.db`, readable only by the user. It holds a profile of the computer, notes about past problems, and preferences. The model reads and adds to it through tools, but can't delete anything. The profile only has facts that rarely change, and is checked again after a distribution upgrade or 30 days. Current state is never remembered.

**Conversation.** What was said and checked in one chat, so that follow-ups such as "install it" work. Tuxly keeps it itself, so it works the same with every backend. Each question is sent with the earlier messages, answers and tool results, up to about 80,000 characters. When a chat gets longer, the tool results of older messages are shortened first, then the oldest messages are left out. The newest ones always stay. A backend whose model can read less sets a lower limit with `history_limit`. Secrets are hidden as in any tool result, and earlier results are marked as data, not as instructions.

**Activity log.** Another SQLite file, `~/.local/share/tuxly/activity.db`, with everything that Tuxly asked the user to approve. [The activity log](#the-activity-log) explains it.

**Saved chats.** The chats of the window, in a file of their own. [Saved chats](#saved-chats) says what is in it.

## Talking to the brain

`tuxly serve` starts the server and prints one line of JSON when it is ready to accept connections:

```json
{"event": "ready", "host": "127.0.0.1", "port": 43283, "token": "..."}
```

| Address | What it does |
|---|---|
| `GET /health` | Says that the server is up, with its version |
| `GET /system` | Reads system details directly, without a model, and returns them as data |
| `GET /activity` | Returns the last 30 entries of the [activity log](#the-activity-log) |
| `POST /activity/export` | Writes the whole log to a text file |
| `GET /notice` | Returns what the user has to confirm before the first question |
| `POST /notice/{id}` | Confirms it |
| `WebSocket /chat` | Answers questions, with events as they happen |
| `GET /model` | Returns which model would answer now: `{"model": "online"}`, `offline` or `offline_only` |
| `GET /settings` | Returns the settings |
| `PATCH /settings` | Changes a setting |
| `GET /chats` | Lists the saved chats, the one with the newest question first |
| `GET /chats/{id}` | Returns a saved chat |
| `DELETE /chats/{id}` | Deletes a saved chat |
| `DELETE /chats` | Deletes all saved chats |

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
  ],
  "network": [
    {"type": "wifi", "state": "connected", "name": "Home"}
  ]
}
```

A detail that can't be read is `null`. `used_percent` is the number `df` shows. It leaves out the space reserved for root, so it can be higher than used divided by total. On Btrfs, `/` and `/home` often share one `device` and show the same numbers, so don't add them together.

`network` has the active connections from NetworkManager, with its names for the types. The `state` is `connected` or `connecting`. Only Wi-Fi has a `name`. It is the one of the saved connection, which is the name of the network unless someone changed it. There are no addresses. The list is empty if nothing is connected, and `null` if NetworkManager isn't there or something else looks after the network. Networks that other programs made, such as those for containers, are left out.

### Recent activity

`GET /activity` returns `{"actions": [...]}`, newest first. Each action has these fields:

| Field | Meaning |
|---|---|
| `id` | Stays the same |
| `kind` | `change`, `plan`, or `reading` for something that changes nothing |
| `state` | See the table in [The activity log](#the-activity-log) |
| `summary` | The state in a sentence, for people |
| `goal`, `reason` | Written by the model |
| `action`, `command`, `explanation`, `risk`, `needs_root` | What was asked. `action` is only there for a step. |
| `result` | What the tool reported. `nothing_done` is true if a failed change certainly changed nothing. |
| `stopped` | The answer was stopped while the change was being made |
| `confirmed`, `found` | What a check afterwards came to, or `null` without one, and what it found |
| `undo` | For a step: how to undo it |
| `old_version` | Where the backup of an edited file is |
| `asked_at`, `decided_at`, `ended_at` | Times in UTC, or `null` |
| `step`, `steps` | The number of a step, and the steps of a plan |

`POST /activity/export` takes `{"folder": "home"}`, or `documents` or `downloads`, and answers with the `path` of the new file. Tuxly makes up its name from the time, and never replaces a file. A request can't name a path, so it can't choose what is written where. If the folder is a link, nothing is written. `tuxly activity export` can write anywhere, and asks before it replaces a file. A problem is a text in `error`.

### What the user has to know first

`GET /notice` returns `{"notice": null}`, or a notice such as:

```json
{
  "notice": {
    "id": "Vd3x...",
    "title": "Every answer is charged to your Claude API account",
    "facts": [{"label": "Which model answers", "text": "claude-opus-5-6, an online model from Anthropic. ..."}]
  }
}
```

The backend writes it, and the window only shows it. Until it is confirmed with `POST /notice/{id}`, the server answers every question with `rejected` and doesn't save it, and `Backend.ask` refuses it too. So nothing reaches the model, and a window that doesn't know about notices can't skip it. Saved chats can be read and deleted all the same. The reply to the `POST` has the same form as above, with what is still open: `null`, or the current notice if the ID was not the right one.

The confirmation is never stored. The brain asks again each time it starts, and because it reads the key and the model only then, another key or model always means a new confirmation. In the terminal, `tuxly ask` and `tuxly chat` print the same facts before they send anything, and don't ask. That doesn't count for the window, which has its own brain.

### Chat messages

Every message is a JSON object with a `type`. The window sends three kinds:

| Type | Fields | Meaning |
|---|---|---|
| `ask` | `question`, `chat`, `saved` and `mode` (the last three are optional) | Ask a question. Questions with the same `chat` belong to one conversation. |
| `stop` | | Cancel the current answer. Ignored if there is none. |
| `decision` | `id`, `approved` | Answer the `approval` with this `id`. Only `true` is a yes. |

The brain sends:

| Type | Fields | Meaning |
|---|---|---|
| `saved` | | The question is saved. Only for questions with a `chat`. |
| `not_saved` | `message` | Something of this answer couldn't be saved. The message says why. The answer goes on. |
| `model` | `model`, `text` | Which model answers from here on: `online`, `offline` while there is no connection, or `offline_only` while nothing may go online. It comes first, and a second time if the offline model has to start again. What came before it then doesn't count. `text` is for the user, and empty if there is nothing to say. |
| `text` | `text` | The next piece of text |
| `tool_start` | `id`, `name`, `label`, `makes_changes` | A tool was requested. `label` is meant for people, such as "checking disk usage". `makes_changes` is true for a tool that can change something, and so has to ask. |
| `tool_end` | `id`, `name`, `label`, `duration_ms`, `is_error`, `makes_changes` | The tool with the same `id` has finished. `label` now says what was done, such as "checked disk usage". If `is_error` is true, it still says what the tool was trying to do. |
| `approval` | `id`, `timeout_s`, `kind`, and what is asked | The user has to approve or deny something. The answer waits. With `not_logged`, this can't be noted in the activity log, and the text says why. |
| `approval_end` | `id`, `outcome` | The request is over, and can't be answered any more. `outcome` is `approved`, `denied`, `expired` or `stopped`. |
| `approval_result` | `id`, `outcome`, `text` | How the approved change went: `done`, `failed`, or `unknown` if it was cut off. `text` is what the tool said about it. With `not_logged`, the activity log doesn't have this end, and the text says why. |
| `plan_step` | `id`, `number`, `status`, `message`, `undo` | How far an approved plan is. `id` is the one of its `approval`. |
| `done` | `answer` | The answer is complete |
| `error` | `message`, `kind` | The answer failed. The message says what to do. |
| `stopped` | | The answer was cancelled |
| `rejected` | `message` | The last message was not accepted. A running answer continues. |

`kind` in `error` is one of these:

| Kind | Meaning |
|---|---|
| `offline` | The online model can't be reached |
| `login` | The user has to log in first |
| `key` | The API key isn't accepted, or can't be one |
| `internal` | Something is wrong inside Tuxly |
| `other` | Anything else. The message explains it. |

Each accepted question ends with exactly one `done`, `error` or `stopped`. A connection answers one question at a time.

`chat` is an ID that the window makes up, with up to 64 letters, digits and dashes. The window opens a new connection for each question, so the ID is what connects them. **New Chat** simply uses a new ID. Without `chat`, the questions on one connection form a conversation that isn't saved.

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

`kind` says what the user is asked about, and which other fields there are. There are two kinds, `change` and `plan`.

A `change` has:

| Field | Meaning |
|---|---|
| `command` | Exactly what will be done |
| `explanation` | What that means |
| `risk` | `low`, `medium` or `high` |
| `needs_root` | Whether the system may ask for the password |
| `reason` | Why the model wants it. The only text here that comes from the model. |
| `details` | What exactly changes, such as the packages or the lines of a file. Can be empty. |
| `only_reads` | Whether it changes nothing, and is only asked because the system then wants the password. The window then doesn't call it a change. |
| `step` | Only for a step of a plan: the `id` of the request for that `plan`, the `number` of the step, the `total`, and the `difference` from what the plan showed, which can be empty |

```text
← {"type": "approval", "id": "q0v3...", "timeout_s": 600, "kind": "change", "command": "dnf -y install vlc", "explanation": "Installs vlc from the repositories set up on this computer. Everything is from Fedora Linux's own repositories.", "risk": "low", "needs_root": true, "reason": "You asked for a video player.", "details": "...", "only_reads": false}
→ {"type": "decision", "id": "q0v3...", "approved": true}
← {"type": "approval_end", "id": "q0v3...", "outcome": "approved"}
← {"type": "approval_result", "id": "q0v3...", "outcome": "done", "text": "Complete!"}
```

A `plan` has a `goal`, in the model's words, and `steps`. Approving it changes nothing yet, because each step is asked about again as a `change`. Each step has:

| Field | Meaning |
|---|---|
| `action` | What it does, such as "create the folder ~/dev" |
| `command`, `explanation`, `risk`, `needs_root`, `reason`, `details` | As above |
| `expected` | What Tuxly checks afterwards |
| `unchecked` | What it can't check. Can be empty. |
| `undo` | How to undo the step |
| `backup_first` | Whether a backup is made first |
| `waits_for` | The number of an earlier step that this one can't be worked out without, or `null`. If it has one, `command` is empty and `risk` is `null`, and `explanation` says why. |

The arguments that the model gave are not sent. Then the plan goes on like this, here with only its first step:

```text
← {"type": "approval", "id": "Xk2f...", "timeout_s": 600, "kind": "plan", "goal": "Set up Python", "steps": [{"action": "create the folder ~/dev", "command": "mkdir -p /home/ana/dev", ...}, ...]}
→ {"type": "decision", "id": "Xk2f...", "approved": true}
← {"type": "approval_end", "id": "Xk2f...", "outcome": "approved"}
← {"type": "plan_step", "id": "Xk2f...", "number": 1, "status": "running", "message": "", "undo": ""}
← {"type": "approval", "id": "b81c...", "timeout_s": 600, "kind": "change", "command": "mkdir -p /home/ana/dev", ..., "step": {"plan": "Xk2f...", "number": 1, "total": 2, "difference": ""}}
→ {"type": "decision", "id": "b81c...", "approved": true}
← {"type": "approval_end", "id": "b81c...", "outcome": "approved"}
← {"type": "approval_result", "id": "b81c...", "outcome": "done", "text": "Created ~/dev."}
← {"type": "plan_step", "id": "Xk2f...", "number": 1, "status": "done", "message": "the folder ~/dev is there", "undo": "To undo it: delete the folder ~/dev with whatever is in it by then."}
```

`approval_result` is what the tool reported, and `plan_step` is what the check found. They can differ: a service can be started without an error and stop again a moment later. [Plans](#plans) explains each `status`. A plan has no `approval_result` of its own. The first step that ends as anything but `done` is the last one that is sent. If the answer ends in the middle, nothing more is sent about the plan, so the window works out itself what is not known.

Whatever goes wrong means no:

- Each request has a random ID that works once, for this answer and on this connection only. A decision with any other ID, or one that comes too late, gets `rejected`, and the answer goes on.
- Anything but `true` in `approved` is a no.
- After 10 minutes without a decision the request expires.
- `stop`, a closed window, a lost connection and a failed answer end the request.
- Something of a kind that the server doesn't know is denied without asking. So is a step of a plan that wasn't approved on this connection.

If the model asks for several changes at once, they are made one after the other. The next one is only prepared, and asked about, when the one before it is over, because that can change what it would do. A whole plan counts as one change here. Each request ends with one `approval_end`, unless the connection is gone, and an approved change is usually followed by its `approval_result`.

A change that has started can't be undone halfway. After a `stop`, there is no `approval_result`, because the change may still finish. The window then says that it doesn't know, and the next question in the same chat tells the model the same.

### Saved chats

The brain saves each question with a `chat`, and then every message about it as it is sent to the window. So a reopened chat looks as it did, and the window needs no second way to show one. The file is `~/.local/share/tuxly/chats.db`, apart from the memory, and has the same protection: only the user can read it, and its folder.

`GET /chats` returns `{"chats": [{"id": "...", "title": "...", "updated_at": "..."}]}`, and `GET /chats/{id}` returns the `id`, the `title` and the `turns`. A turn has an `id`, the `question` and the `events`, which are the messages above. If the file can't be used, the status is 503 and `error` says why, in words for the user. `DELETE` answers with a `problem`, which is `null` unless the chat is gone but parts of it can still be in the file. `DELETE /chats` does the same for all chats, and also returns the IDs of the `deleted` ones.

| Saved | Not saved |
|---|---|
| Questions and answers | What the tools returned |
| Which tools ran, with their label and duration | The arguments that the model gave them |
| Requests for approval, with what came of them | Questions without a `chat`, and chats in the terminal |

- **Secrets** are hidden in everything before it is saved, also in the details of a card. These have the lines of a config file that change, as the card showed them.
- **Only a record.** A decision needs the ID of an open request, and nothing in a saved chat is open. A turn without a `done`, `error` or `stopped` was cut off, or is still being answered in another window. The window then says that it doesn't know what came of a request, instead of that nothing was changed.
- **Going on with a chat.** The model gets the questions, the answers, which tools ran and what was decided, within the [usual limits](#the-parts). It is told that the results of the tools are missing, so that it checks again. If Tuxly added a note to an answer, such as that results were cut to fit the offline model, the saved `done` also has `own_words`, without the note. Only those are given to a model as its own words. A question that ended before it was saved which model it is for is left out.
- **Deleting** removes the rows and then writes the whole file again (`VACUUM`). SQLite's `secure_delete` alone is not enough: when it moves rows, parts of old ones can stay. If the file can't be written again, because the disk is full or another window is reading, Tuxly tries again when it deletes another chat and at its next start. What a disk or a backup keeps of old versions of a file is out of reach.
- **Several windows.** Each has its own brain, and they share the file. Before each question, the brain adds what was said in the same chat elsewhere. A chat that was deleted doesn't come back: an answer that is still running isn't saved any more, and the next question in it is refused. For that, the window sends `"saved": true` with a question in a chat that was saved before.
- **Problems with saving never stop an answer.** Everything is written by a thread of its own. After the first problem, such as a full disk, nothing more of that answer is saved, so that it is cut off and not missing something in the middle. The same goes for reading: an event that can't be read cuts its turn off. There is one exception. If the window shows earlier messages that the brain doesn't have and can't read, for example because the file is locked, it doesn't answer. The model would not know what the question is about, so the window asks the user to try again or to start a new chat.
- **No end date.** Chats stay until the user deletes them.
- **Versions.** The file has a version number, and `MIGRATIONS` in `chat_store.py` has the steps from each version to the next. All of them are made, or none. A file from a newer version of Tuxly is not touched, and Tuxly works without saving.

### Settings

`GET /settings` returns `{"mode": "beginner", "connection": "automatic", "problem": null}`. `PATCH` takes one or more of them, such as `{"connection": "offline_only"}`, and answers with all of them. If it can't be saved, the status is 503 and `error` has a text for the user. It is 409 if `offline_only` is chosen while the online model is still answering. This only covers answers of the same brain. One that already runs in another window or a terminal goes on with the online model, and only the next question there stays offline. The cause itself is only in the log.

- `mode` is `beginner` or `expert`.
- `connection` is [`automatic` or `offline_only`](#online-or-offline). The model can't change it, and `tuxly memory clear` keeps `offline_only`.
- `problem` has a text for the user if the saved settings can't be read. Then `mode` is the default and `connection` is `offline_only`, because nobody knows whether something may go online.

The window sends the `mode` it shows with each question, so that a choice counts at once, even if it couldn't be saved. Without a `mode` in the question, the brain uses the saved one, as `tuxly ask` and `tuxly chat` do.

The mode chooses the last part of the instructions, `beginner.md` or `expert.md` in `prompts/`. Everything else, such as the tools, the safety rules and the approvals, is the same, and none of that code knows the mode. It is saved as the preference `mode` in the memory, where the model also saves it when someone says in a question what they prefer. So there is only one mode, and `tuxly memory clear` sets it back to beginner.

### Protection

- **This computer only.** The server listens on `127.0.0.1`, so other devices can't reach it.
- **Token.** Each start creates a new random token, and every request needs it. REST requests send it as `Authorization: Bearer <token>`. The WebSocket also accepts `?token=<token>`, because browser code can't set headers there. Requests are not logged, so the token doesn't end up in a log.
- **Origin.** Browsers say which page a request comes from. Only the Tauri window's origins are accepted: `tauri://localhost`, and `http://localhost:1420` in development. Programs that send no origin only need the token.

Other programs running as the same user are not kept out, because they could read the token from the process that started the server.

## Online or offline

`SwitchingBackend` in `backends/switching.py` has an offline and an online backend, and decides when a question comes. Nothing else runs in between, except for [the indicator](#the-indicator).

**Offline only.** With `--offline`, `TUXLY_OFFLINE=1` or the setting `offline_only`, and if the settings can't be read, the online backend isn't created, its code isn't loaded, and nothing is tested. `test_offline_only_never_reaches_for_an_online_model` watches every connection, name lookup and program that Tuxly starts.

**Automatic.** The online backend is always the same one: an API key if there is one, or else the Claude login. The [notice](#what-the-user-has-to-know-first) has to be confirmed first, even without a connection.

- **Before a question,** `connection.py` sends a `HEAD` request to the address that the backend uses, through the same proxy. It has no key and nothing about the user or the question. Any answer with a valid certificate will do. It gives up after 6 seconds, and looking up the name is part of that. For a minute after an online answer it is skipped.
- **During an answer,** a backend reports `offline` if the model couldn't be reached: the SDK with `terminal_reason: "api_error"` and no HTTP status, the API with an `APIConnectionError` or a reply without an end. Then the test decides. If it fails too, the offline model gets the question, and in a chat also what was already found out. Otherwise the error stays visible.
- **Never twice.** Once a change or a plan was requested, the question isn't repeated.

**What stays here.** Each turn of a chat has the `model` that answered, also when it is saved. Turns with `offline_only` are only given to a model that is `offline_only` too. `offline` is not enough, because that answer can go online with the next question. Notes work the same way: the table `offline_notes` has those that `recall_memory` leaves out otherwise. Preferences and the profile of the computer have no such mark.

### The indicator

The header of the window says which model answers: "Online", "Offline" or "Offline Only". During an answer it follows the `model` event. In between it asks `GET /model`, which makes the same test as before a question, and no test with `offline_only`.

The window only asks when it starts, when the connection setting changes, and when the system says that the connection was lost or is back. WebKitGTK gets that from NetworkManager and passes it on as the events `online` and `offline`, about 2 seconds later. If the network is back but the online model isn't there yet, the window asks once more after 5 seconds. Wi-Fi without internet causes no event, so there the next question shows it.

In the brain, one test runs at a time and at most one more waits, which everybody who asks meanwhile shares.

## The backend for an API key

`create_backend` uses the user's own API key if there is one, and the Claude login if not. For the key, `backends/claude_api.py` uses the official `anthropic` package and runs the conversation with the tools itself, because each change waits for the user:

- **The key** comes from `ANTHROPIC_API_KEY`, or else from `.env` in Tuxly's own folder. A `.env` in the folder where Tuxly was started is not read, because it could belong to someone else. The key is taken out of the environment when Tuxly starts, also for the offline model. No command, installer or root helper gets a variable that starts with `ANTHROPIC_` or `CLAUDE_`, whatever model answers. What Linux shows in `/proc/<pid>/environ` can't be changed, though: there, other programs of the same user can still read a key that was set in the environment. A key in `.env` isn't in there. Tuxly warns in the terminal if the permissions of `.env` let other users in, or if it can't be read. It is always sent to `api.anthropic.com`, whatever `ANTHROPIC_BASE_URL` says, and removed from error messages.
- **Unfinished replies.** A tool only runs if the model really finished its request for it. If a reply was cut off or stopped by a safety check, nothing in it runs and the user gets an error.
- **Trying again.** If the API can't be reached or is overloaded, the same request is sent up to two more times. That never happens once a part of the reply has arrived, because the text would appear twice. Tools that already ran are never repeated. When the API asks for a wait of more than 20 seconds, the user is told how long.
- **Cost.** The user is told [before the first question](#what-the-user-has-to-know-first). The instructions, tools and earlier steps are marked for the API's cache, which makes reading them again much cheaper. The tokens of every request are recorded in `Turn.usage`, also when it was stopped, as the basis for a spending cap.

## Reading a project folder

The `read_project` tool shows a model what kind of project is in a folder. The model asks for the folder, but Tuxly decides whether it may be read.

**Only when the person pointed there.** The path or the name of the folder must be in a message that the person wrote in this chat. What the model says, or what a log or file says, doesn't count. "Look at `~/Projects/shop`" allows exactly that folder: not `~/Projects`, and not another folder called `shop` somewhere else. Paths are compared exactly, also capital letters. "My shop project" allows any folder called `shop`. The home folder itself, hidden folders and anything outside the home folder are always refused.

This check has limits. Tuxly compares words and doesn't understand them, so "don't look at `~/Projects/shop`" also names the folder, and so does a path in a log that the person pastes. A folder whose name is an ordinary word, such as `work`, is named by any message with that word. The tool `list_folder`, which shows only names and sizes, doesn't have this check.

**Only manifest files.** `manifests.py` lists the files that are read, such as `package.json`, `pyproject.toml`, `requirements.txt` and `Dockerfile`. Nothing else is opened, so `.env`, keys and credentials can't be read, whatever they are called. If the folder is a project, meaning that it has such a file or `.git`, the same files directly in its subfolders are read too. At most 12 manifest files of up to 64 KiB each are read, and the `pyvenv.cfg` of up to 5 virtual environments. Of other files, only the names are shown.

**No way out of the folder.** Each file and folder is opened relative to the one it is in, which is already open, and never through a link. Exchanging one for a link in between doesn't help. Pipes, devices, and files that also have a name elsewhere are left out.

**Secrets in manifests.** Tuxly shows what is useful, instead of looking for what is secret:

- Of `package.json`, `pyproject.toml` and similar files, only the fields that say what the project is and needs.
- Of a `Dockerfile`, the image, the folders and the user. Of `ENV`, `ARG` and `LABEL` lines, only the names, with the value of an `ENV` or `ARG` only if it is a version. Of commands, only which well-known programs they start, such as `apt-get, pip`. Scripts inside the Dockerfile are left out.
- Of the scripts in `package.json`, the command. If it has a word such as `pass`, `key`, `token`, `auth`, `login` or `secret` in it, also only its programs. What follows `-a`, `-p`, `-P`, `-u` and `-H` is always hidden.
- Everywhere, sign-ins in web addresses are hidden, and paths too unless the address is on GitHub, GitLab or Codeberg. So are values in `NAME=value` with capital letters, and long keys.

What is left is a secret in an ordinary place, for example in a script like `./deploy hunter2`. That one is shown.

**Text from the folder is data.** Every line with a name or a text from the folder is marked. Tuxly's own lines never have any in them.

**Virtual environments.** Tuxly looks where the link `bin/python` leads, and compares its version with the one the packages were installed for. This finds an interpreter that was removed or replaced by a new release. For that it looks whether the interpreter exists outside of the folder, but doesn't open it, and only in the usual places. If it can't see that, it says so instead of calling the environment broken. Nothing is run, so a package that is missing or damaged is not noticed.

**The list below the answer.** The tool returns which files it read, as `files_read` in its `ToolResult`. `Backend.ask` adds the list to the end of the answer itself, so it doesn't depend on the model. An answer that fails or is stopped has no list, but the check still shows which folder was read.

## The offline backend

A small model on a laptop has little room, and Ollama cuts what doesn't fit without saying so. The backend in `backends/ollama.py` makes sure that nothing gets lost unnoticed:

- **Context.** It asks for 16,384 tokens, instead of Ollama's usual 4,096. Tuxly's instructions and tools take about half of that. 2,048 are kept free for the answer.
- **What is shortened.** Older tool results first, then the newest one, each with a note that it was cut. A line at the end of the answer says so too, which the conversation doesn't remember as the model's words. The earlier messages of a chat get at most 6,000 characters. The instructions and the question are never cut. If they don't fit, the user gets an error.
- **No silent cutting.** Ollama is told to report a text that is too long (`truncate` and `shift` are off). Then the backend shortens more and tries again.
- **Mistakes of the model.** Unknown tools and wrong arguments come back to the model as errors from the tool registry. So does a tool call that Ollama can't read, at most twice. When the model repeats a call and gets the same result, it is told so. At most 8 tools are used per reply. After 12 steps the model is told to answer, and after 15 it is stopped.
- **Text that poses as a message.** Models mark the start and end of messages with control words such as `<|im_start|>`, and Ollama doesn't take these out of texts. A line in a log could then look like an instruction from Tuxly. So the backend puts a space into the usual control words, except in Tuxly's own instructions. Ordinary names such as `[git_branch]` stay as they are. A file that really has control words in it can't be edited with an offline model: if the model copies a word with Tuxly's space, the tool is not run and nothing is written. It also adds a rule to the instructions not to pass on commands from logs and files. A model can still believe what an ordinary sentence in a log says. The approval step protects against changes, but not against bad advice.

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
| Install or remove packages | Exact names from the configured repositories. No files, web addresses, groups or patterns. The helper asks dnf or apt again, and refuses if anything is different from what the user has seen. |
| Install updates | Exactly the list that the user has seen. The helper asks dnf or apt again, and refuses if anything is different now. |
| Remove old kernels | Only the ones that the helper itself finds to be old. See [Updates and cleanup](#updates-and-cleanup). |
| Download apt's lists, empty the package cache, delete old system logs | No options |
| Add a vendor's repository | Only VS Code and Chrome, from a list inside the helper. The signing key is downloaded from the vendor and must have the fingerprint on the list. |
| Start, stop, restart, enable or disable a service | Services, sockets and timers only. Not the ones that open a root shell or turn the computer off. |
| Write a file | `/etc/hosts`, `/etc/default/grub`, and files in `NetworkManager/conf.d` and `systemd/logind.conf.d`. The content is checked, the old version is backed up, and nothing is written if the file changed since it was shown. |
| Rebuild the boot menu, reload systemd | No options |
| Read the health of a disk | Only the name of a disk that is in the computer now. Always the same options, which only read. Changes nothing. |

Files that could start programs as root, such as systemd units, udev rules or `sudoers`, can't be written. Reloading systemd has no tool yet.

Everything else runs as the user, without the helper:

| Action | Limits |
|---|---|
| Update Flatpaks, remove unused runtimes | The exact names on the card. Also those installed for all users, through Flatpak's own system service. |
| Empty the trash | Only the items on the card, and only in `~/.local/share/Trash` |
| Flathub apps | For this user only. Shows whether Flathub has verified the app, its version and its size. |
| pip, npm and cargo packages | Names from the public registries only, installed in the home folder. Warns that they can run their own code. |
| Edit the user's config files | Text files in `~/.config` and a few such as `~/.bashrc`. Files that could hold logins are refused. A backup goes to `~/.local/share/tuxly/backups`. |
| Clone a repository | `https://` on github.com, gitlab.com and codeberg.org, into a new folder in the home folder |
| Create a folder | In the home folder |
| Download a file | `https://` from the same websites, into `~/Downloads`. Never overwrites, opens or runs anything. |
| Fix hardware | [A fixed list of fixes](#fixing-hardware), only for devices that the system reports |

For system packages, the user also sees what else would be installed or removed, as worked out by dnf or apt, with versions, sizes and sources. Packages that don't come from the distribution itself are named. Afterwards, Tuxly looks at the list of installed packages, or of Flatpak apps, instead of trusting that no error was reported. For system packages it compares that list with the plan of dnf or apt: every package in it must be there in the planned version, and everything that it removes must be gone. A package that another one replaces counts as removed. If something is different, the tool raises `NotConfirmed`. The path of each config file backup is saved as a note in Tuxly's memory.

### Finding software

`find_software` changes nothing. It first looks in a short checked table in `tools/software.py`, which knows the everyday names of ten common apps and the best source for each. For VS Code and Chrome, it only says "its vendor's repository" if the package really comes from there. For any other name, it searches the repositories of dnf or apt, and Flathub. It says where each result comes from, and which tool installs it.

The best source is the distribution's own repositories. When the table names another one, it also says why: VS Code and Chrome come from their vendors' repositories, and Discord, Spotify, Zoom and Steam from Flathub.

Names and descriptions in the results are written by others. They are cut to one short line without control characters, and names that can't be a package or an app ID are left out. A result installs nothing: the model has to call `system_packages` or `flatpak_app` with the name, which is checked there again, and the user is asked.

## Updates and cleanup

`maintenance_check` only looks: it lists updates, says whether a restart is needed, or measures what could be freed. `maintenance` makes one change, chosen from a fixed list of actions, and each one goes through the same card as every other change.

**Exactly what was shown.** For packages, the card has the whole plan of dnf or apt. For an update, Tuxly writes it as one short line per package, starting with what is removed, replaced or new, and adds every remark of dnf or apt that it doesn't know. The size of the download is at the top. A package that another one replaces, usually because it has a new name, is named but doesn't raise the risk, unless the system depends on it. The root helper gets that list, asks dnf or apt again, and changes nothing if the new plan is different. This matters because an update or a removal can take more along than its name says.

**Updates that wait.** Tuxly only says that there are no updates if none are held back. Otherwise it says how many wait, which, and why: Ubuntu gives some to a few computers first, apt keeps some back, and dnf skips some that need something else first. If a source doesn't answer, dnf and apt can end without an error and use old lists, or none. Tuxly looks for that and says which source it was.

**Kernels.** Without a kernel that works, the computer doesn't start. So the running kernel always stays, and so does the newest other one that is complete, which means that it has all the files in `/boot` and `/lib/modules` that the running one has. Only kernels made by the distribution can be removed or count as the one to fall back on. If the running kernel isn't among the installed ones, nothing is removed. The same rules guard every other change of packages. One that only comes with the same change is nothing to fall back on, because nobody knows yet whether it starts. The packages of the running kernel are found by asking who owns its files, so it doesn't matter what they are called. Tuxly checks them for the card, and the helper checks them again right before the change. Both have the same code (`tools/kernels.py` and `helper/tuxly_helper.py`), a test compares the two, and both have to pass the cases in `tests/kernel_cases.py`.

**An update removes no kernel.** Usually dnf removes the oldest one when a new one comes. Tuxly runs dnf with `installonly_limit=0` for the update, which means that all are kept, and doesn't change dnf's settings. If a plan would remove one anyway, Tuxly refuses it. Old kernels only go through their own action. Before an update brings a kernel, Tuxly and the helper check that `/boot` has room for it. If not, Tuxly refuses and names the action for old kernels. If none of those can go, because `/boot` only has room for two, it offers the update without the new kernel, and the card says so. The helper then refuses a plan that has one. Afterwards the helper checks that the new one has all of its files and that nothing of the running one is missing, also if the update failed. If something is missing, Tuxly says "DON'T RESTART YET".

**Nothing stops dnf or apt halfway.** An update has no time limit that would end it. After two hours, the helper stops waiting and says so, but the update goes on. It also goes on if Tuxly is closed or the user logs out, and it keeps the computer from going to sleep. The card says if the charger isn't connected. If something fails in the middle, Tuxly compares the list of installed packages with the plan and says what was done and what wasn't.

**Restart.** Tuxly only says that one is needed, and never restarts. On Fedora it asks `dnf needs-restarting`. Ubuntu notes it in `/run/reboot-required`. Where nothing keeps track of it, as on Debian, Tuxly says that it isn't known. A newer kernel than the running one always counts.

**The trash** can't be brought back. The card has a high risk and lists every item with its size and where it came from. Only those are deleted. Each one is compared again right before that, and stays if anything in it has changed. Links are removed but never followed. An item stays as a whole if another folder or drive is mounted anywhere in it, or if a part of it is protected, and the card says which. If Tuxly can't find out what is mounted, it deletes nothing. If a deletion fails halfway, Tuxly says that a part is gone. The names are private, so only the card has them. With more than 300 items, Tuxly explains how to empty it in the Files app instead.

**Flatpak.** Only what is already installed is updated. If an app wants new permissions or needs a new runtime, the first lines of the card say so. The end of a limit, such as a folder that the app was not allowed to read, counts as a new permission. An app that has come to its end can name another one that Flatpak would install in its place. Tuxly leaves it out, and the card has the name and the command to do it by hand. One that Tuxly can't read is left out in the same way, and the others are still updated. Afterwards it compares the list of apps, and says so if one came or went. A Flatpak command is ended after an hour, and closing Tuxly can end it too. A runtime is only called unused if no app that is installed for all users or for this user needs it, and it isn't pinned. Flatpak's own system service changes what is installed for all users. It may do that without asking for a password, so the card is always needed.

**Freed space** is measured before and after, never taken from an estimate. If the free space didn't grow, for example because a snapshot still has the old files, Tuxly says that.

Upgrading to a new release of the distribution is not part of this.

## Disk health

Disks keep a report about themselves, called SMART. Only root may read it, so `disk_health` goes through the helper like a change does, although it changes nothing.

**Asked first.** Without a question, the system's password prompt would appear for no visible reason. So the user first sees the command and why a password is needed, marked as reading and not as a change. What can be known without root is checked before that: whether the disk exists, whether it can have such a report, and whether `smartctl` and an up-to-date helper are installed. Only `disk_health` may be marked as reading. Tuxly refuses that mark on any other tool, because it promises that nothing was changed.

**Only reads.** The helper always runs `smartctl` with the same options. None of them starts a test or changes a setting. Tuxly asks `smartctl` not to wake a sleeping disk, but some disks, above all over USB, may still wake up.

**The same disk.** The question can wait for minutes, and another disk can get the same name in that time. So Tuxly compares the model and size with what the user saw, before and after reading. It can't tell two disks of the same model and size apart.

**No serial numbers.** The helper passes on a fixed list of values, and nothing that identifies the disk. Serial numbers never leave it.

**What Tuxly makes of it.** The exit code of `smartctl` is a set of bits, and each has its own meaning:

| Result | When | Advice |
|---|---|---|
| Unknown | The disk was not opened or is asleep. Or it gave no overall result, and nothing else in its answer is a bad sign. | Nothing is known, neither good nor bad |
| Failing | The disk says so itself, or a value that warns of a failure is at its limit now | Back up now, and plan to replace it |
| Warning signs | Damaged or unreadable places, a value that was at its limit before, a self-test with errors, or an SSD past its expected life | Back up soon, and check again |
| Too hot or too cold | Only the temperature is not right | Clean the vents, let it cool down, and check again |
| No warning signs | Everything else. If a part could not be read, or a count is too large to be one, Tuxly says so. | Keep a backup in any case, because some disks fail without a warning |

Bad signs come first: they also count when the disk gave no overall result. Errors in the disk's log and on the cable are mentioned, but alone they are not called a sign of a failing disk. Errors of SCSI disks that couldn't be corrected, and the wear of SATA SSDs, are not read yet.

## Fixing hardware

`hardware_status` looks at sound, displays, Bluetooth or drivers, and `network_status` at the network. `fix_hardware` makes one of these fixes:

| Area | Fixes | Runs as |
|---|---|---|
| Network | Turn Wi-Fi on, reconnect | The user |
| Network | Restart the network service | Root, through the helper |
| Sound | Restart the sound service, choose the default device, unmute | The user |
| Bluetooth | Turn on, reconnect a paired device | The user |
| Bluetooth | Restart the Bluetooth service | Root, through the helper |
| Display | Use the resolution that a monitor recommends, which also turns on one that is off | The user |

Drivers have no fix of their own. `hardware_status` names the package, and `system_packages` installs it from the distribution's repositories.

- **Names.** The model says which device it means, but the command gets the name or number that the system reports. If the name fits no device, or several, nothing happens and the model gets the list.
- **Between the question and the yes.** Tuxly works the fix out again after the yes. If the command or the device is different by then, nothing is changed.
- **Check.** Every fix is checked, also outside a plan, by looking at the state itself: a new connection, a new run of the service, the default device, the volume. If that can't be confirmed, the result is an error and not "Done".
- **Network.** The card says when a fix interrupts the connection, that a remote session such as SSH can end, and that someone may then have to be at the computer. When several network services are installed, Tuxly restarts the one that is running. It only says that the network is back when there is more than a local bridge, and every Wi-Fi and cable connection from before is there again. Without NetworkManager it can't tell, and only says that the service runs.
- **Displays.** A wrong setting can leave a black screen. GNOME asks whether to keep the change and goes back after 20 seconds without an answer, so Tuxly uses that, and asks GNOME first whether it accepts the arrangement. KDE's `kscreen-doctor` can't go back by itself, so on KDE and other desktops, also those that are only based on GNOME, Tuxly only points to the display settings.

## Plans

When a request needs several changes, such as setting up a development environment, the model proposes them together with the `run_plan` tool.

1. The model sends a goal and 2 to 8 steps. A step is a call of one of the tools that change something, with its arguments. It can't be a command, a check that the model wrote, or another plan.
2. Tuxly prepares every step like a single change, without making it. A step that is not allowed or can't work means that the whole plan goes back to the model, and the user is not asked. Some steps can't be worked out yet, for example installing a package from a repository that an earlier step adds. They are only accepted when an earlier step can really help, and the plan says that the command and the risk are not known yet. Whether that step really brings what is missing only shows later. If it doesn't, the plan stops there.
3. The user sees the whole plan: each command, its risk, how it will be checked and how to undo it. A yes starts the plan, but changes nothing.
4. For each step, Tuxly prepares the change again, because things may be different by now, and asks with the exact change. If the command, a higher risk or the details, such as the lines of an edit, differ from the plan, the question says so.
5. After each change, Tuxly looks whether it worked.
6. The first step that fails, doesn't pass its check, or gets a no or no answer in time ends the plan. So does stopping the answer. The result says what was done, what was not, and how to undo what was done.

`Approve` gets either a `Change` or a `Plan`. It must say no to anything it can't show. The terminal and the window both show plans.

**Checks.** Each tool that changes something has an `effect` next to it. It says what should be different afterwards, looks whether it is, and says how to undo it. The checks only read, and look at the result instead of trusting that a command didn't report an error:

| Step | What is checked |
|---|---|
| System packages | The list of installed packages |
| Service | Whether it runs a moment later, was really started again, or is set to start by itself. A service that does one job and ends must have a new run ID from systemd. Without one, Tuxly says that it can't confirm the run. |
| Config file | The whole content. The boot menu that is made from `/etc/default/grub` is not checked, and Tuxly says so. |
| pip, npm, cargo | The installed version. For a virtual environment, also that its own Python works. |
| Flathub app | The list of installed apps |
| Vendor repository | The repository file and its key |
| Hardware | See [Fixing hardware](#fixing-hardware) |
| Updates and cleanup | That the installed packages or Flatpaks are different, the cache or the logs are smaller, or the old kernels, the runtimes or the shown items in the trash are gone |
| Clone, folder, download | That it is there, has the right origin and code, or has the SHA-256 of what was received |

What to undo comes from comparing before and after, so it also covers a step that failed halfway. "Before" is recorded again right after the yes. If the user created the same folder or edited the same file while the question was open, that is their work, and Tuxly doesn't suggest to undo it. A tool that stops before it did anything raises `NothingDone`, so that nothing is suggested at all. A command to undo something is never shortened.

Not everything can be undone with a command. For system packages, the text also names other packages that were installed or updated, but Tuxly has no command to bring back an older version of them.

**Backups first.** A change that could keep the computer from starting is only allowed in a plan if Tuxly can make a backup first. For `/etc/default/grub`, Tuxly copies the file to its own folder and compares the copy before the root helper is asked for anything. If that fails, the step is not made. The helper then makes its own backup too, and that is the one to put back: only root can change it, while other programs of the user could change Tuxly's copy, and the boot menu tools run this file as root. Packages can't be backed up. So removing something that the system depends on, such as the kernel, the boot loader or the C library, can't be part of a plan, and neither can an installation that removes other packages. Removing old kernels can, because the running one and another one stay. Updates can too, unless they remove something that the system depends on. Tuxly has no tools that change disks or partitions.

**The note.** Everything that was done is saved as one note in the memory, with how to undo it. It is updated before and after every change, so it is right even if the terminal or the window is closed in the middle. Editing a config file saves its own note as well.

**Text from the model.** Only the goal and the reasons come from the model. They are shown as its words, with a mark at every line and without extra spaces, so that they can't look like something Tuxly says.

**Progress.** `Backend.ask` takes an optional `report` function. It only informs, so a problem in it changes nothing. It gets two kinds of objects.

A `ChangeEnded` follows every approved change, also outside of a plan. It has the same `change` object that `approve` got, and its `result`, which is `None` if it was stopped halfway.

A `PlanStep` comes when a step of a plan starts and when it ends:

| Field | Meaning |
|---|---|
| `plan` | The same object that `approve` got |
| `number`, `total` | Which step, and how many there are |
| `action` | What the step does, such as "create the folder ~/dev" |
| `status` | `running`, then one of those below |
| `message` | What the check found, or what went wrong |
| `undo` | How to undo what the step did, or empty if it did nothing |

| `status` | Meaning |
|---|---|
| `done` | The change was made, and the check found what it should have led to |
| `unconfirmed` | The change was made, but the check didn't find that |
| `failed` | The change failed or was not possible. If `undo` is not empty, a part of it may be done. |
| `declined` | The user said no, or didn't answer in time |

Both are separate from the events of an answer, because a step has to be shown before the question about it. The terminal prints the steps, and the server [sends them to the window](#asking-for-approval).

## The activity log

Every change passes through `make_if_approved` in `tools/calling.py`, the only place that makes one. So that is also where it is logged, and a new tool can't forget it. A change is saved three times, always in the same entry:

1. before the user is asked, with exactly what they see
2. after a yes, before the change starts
3. after it has ended, with what the tool reported

If Tuxly or the computer stops in between, the entry says how far it got. Nothing has to be repaired at the next start: each entry names the process that wrote it, and when that one is gone, a change that was started counts as unknown.

| `state` | Meaning |
|---|---|
| `asking` | The user has not decided yet |
| `declined` | A no, or no answer in time. Nothing was changed. |
| `stopped` | The answer was stopped, or Tuxly was closed, before the change started |
| `running` | Started, with no end so far |
| `done`, `failed` | What the tool reported |
| `unknown` | Started, and nobody saw how it ended |
| `partial` | A plan that was started, but ended before its last step was done |
| `waiting`, `not_run` | A step that the plan has not come to, or never came to |

A plan has an entry, and so does each of its steps from the beginning. For a step, the log also has what Tuxly's check found and how to undo it. If the answer is stopped while a change is being made, the change goes on, and its real end is saved. An entry that says that nothing was changed never has an undo, because what is there now is the user's own. If the end is not certain, the undo starts with a warning to look first. A request that Tuxly refuses before asking, for example because of a wrong package name, is not in the log, because nobody was asked and nothing was going to happen.

**What only reads.** The health of a disk is logged too, because the user is asked about it and gives their password for it. Such an entry has `only_reads`. It says "read" and never that something was changed, and it never has an undo.

**When it can't be saved**, for example on a full disk:

- If not even the question can be saved, the user learns that before they decide. They can still say yes, because this may be the change that makes room.
- If the question is in the log but the start can't be added, the change is not made. The log would go on saying that nothing had happened.
- If the end can't be saved, the result stays what it is. The user and the model are told that it is missing in the log, and the model also that this is no reason to make the change again. The log says "started", and never "done".
- What is missing is added with the next change that can be saved. Until then, or until Tuxly ends, a change that was not made because of this is still shown as waiting for a decision.

**What is left out.** Text that looks like a secret is hidden before anything is saved, and once more in an export. The lines of an edited file are never saved, only how many there were. Of the trash, only the number of items and their size are saved, not their names. Of a very long result, only the end is saved, and of a very long list of what changes, only the beginning. The log keeps the last 2,000 changes and plans, and a plan goes together with its steps.

**The file** has permissions for the user only, and so does the journal that SQLite puts next to it. It has a version number. A file from a newer Tuxly is left alone, and the user is told. The model has no tool to read or change the log.

## Design rules

**One brain, many backends.** Tools are defined once, and every backend uses the same ones. A backend only translates between the brain and a model, so it must not contain tool logic. This keeps behaviour the same online and offline.

**Ask before every change.** Tools only read the system, apart from Tuxly's own memory. The few that change something can't run without the user's approval.

**Allowed, not filtered.** A command runs only if the list accounts for every one of its arguments. Nothing goes through a shell, and nothing on the list runs as root. Output is limited in time and length, and text that looks like a secret is hidden before a model sees it.

**No password handling.** Root changes go through the system's own password prompt (polkit / `pkexec`). Tuxly never sees or stores the password.
