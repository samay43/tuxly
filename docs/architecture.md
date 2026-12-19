# Architecture

🚧 This describes the planned design. So far the tools, the backend interface and the Claude Agent SDK backend exist, used through the `tuxly ask` command. The rest is not built yet.

```mermaid
flowchart TD
    window["Desktop window<br/>Tauri + React"]
    subgraph brain["Python brain (local service)"]
        server["FastAPI server"]
        agent["Agent loop"]
        tools["Tools<br/>defined once"]
        interface["Backend interface"]
        db[("SQLite<br/>chat history, activity")]
    end
    ollama["Ollama<br/>offline"]
    sdk["Claude Agent SDK<br/>online, development"]
    api["Claude API<br/>online, user's own key"]
    system["Linux system"]

    window <-->|"WebSocket on localhost"| server
    server <--> agent
    server --> db
    agent <--> interface
    agent --> tools
    tools --> system
    interface <--> ollama
    interface <--> sdk
    interface <--> api
```

## The parts

**Desktop window (`app/`).** Shows the chat, the history and a system overview. Tauri will start the brain in the background as a sidecar process.

**Brain (`brain/`).** Runs the agent. It receives messages from the window, asks a model what to do, runs tools and streams the answer back. The connection stays on `localhost` and also carries approval requests and answers.

**Tools.** Functions that inspect the system and, later, change it.

**Model backends.** Ollama runs a local model with no internet. The Claude backends provide a stronger model when the machine is online.

**Storage.** Chat history and activity will be kept in a local SQLite database.

## Design rules

**One brain, many backends.** Tools are defined once, and every backend uses the same ones. A backend only translates between the brain and a model, so it must not contain tool logic. This keeps behaviour the same online and offline.

**Read-only first.** Tools can only read the system until the Approve / Deny card exists in milestone 4. After that, the default is to ask before every change.

**No password handling.** Root commands will go through the system's own password prompt (polkit / `pkexec`). Tuxly will never see or store the password.
