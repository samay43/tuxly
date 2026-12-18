# Linux Agent — Project Plan

_Last updated: 2026-12-18_

## What it is

A general-purpose AI agent for Linux that can diagnose and fix problems, install and set up software, and keep the system maintained. You talk to it in a desktop chat window (a terminal version comes later).

It works **offline** with a local model and switches to a stronger **online** model when internet is available. Example origin case: a fresh Fedora install with no Wi-Fi driver, where no internet means no cloud coding agent can help.

## Who it's for

Both Linux beginners and experienced users. Same engine, two modes:

- **Beginner mode:** plain-language explanations, confirms each step
- **Expert mode:** shows exact commands, minimal explanation

## Version 1 scope

**Capabilities**

- Diagnose & fix problems (Wi-Fi, sound, display, Bluetooth, drivers, boot)
- Install & set up software
- System maintenance (updates, disk cleanup, health checks)

**Supported distros:** Fedora, Ubuntu / Debian

**Permissions:** user-chosen in settings. Default is "ask before every change". Until the approval card exists, the agent is **read-only**.

**Features**

- Chat history (saved sessions)
- Beginner / expert toggle
- Online / offline indicator (auto-switches)
- System overview panel (distro, hardware, disk, network)
- Basic Approve / Deny card for any change

**Deferred to the OWASP safety project:** permission levels, command allowlists, `pkexec` hardening, activity log, prompt-injection defenses, undo/rollback, dry-run.

## Interface

- **Layout:** three panels: history (left), chat (centre), system overview + activity (right)
- **Approvals:** inline card in the chat showing the command, what it does, a risk level, and Approve / Deny
- **Theme:** follows the system's light/dark setting
- **No first-run wizard:** the app opens straight into chat with safe defaults (beginner mode, ask before every change, offline model)
- **Settings page:** mode, permission level, Claude API key (optional), offline model choice, clear history
- **Root commands:** use the system password prompt (polkit / `pkexec`). The app never sees or stores the password.
- UI work follows Vercel's Web Interface Guidelines: https://vercel.com/design/guidelines

## Tech stack

| Part | Choice |
|---|---|
| Desktop window | Tauri + React |
| Agent brain | Python, run as a local service that Tauri starts (sidecar) |
| Window ↔ brain | FastAPI + WebSockets on `localhost` (streams text, approval requests, answers) |
| Offline model | Ollama (binary + model shipped with the app) |
| Online model (dev/demo) | Claude Agent SDK, using the developer's own Claude Pro login |
| Online model (users) | Claude API, user's own key (bring-your-own-key) |
| Storage | SQLite (chat history, activity) |
| Packaging | AppImage (offline/USB), `.rpm`, `.deb` |

**Design rule: one brain, many backends.** Tools are defined once. Model backends (Agent SDK, Ollama, Claude API) are swappable and all use the same tools.

## Milestones

1. **Brain in the terminal:** Python agent with read-only tools, Agent SDK backend
2. **The window:** Tauri + React three-panel UI connected over WebSockets
3. **Offline + online:** Ollama backend, API-key backend, online/offline indicator
4. **Real capabilities:** fix / install / maintain tools for Fedora and Ubuntu, behind the Approve / Deny card
5. **Packaging:** AppImage, `.rpm`, `.deb`

→ Then the **OWASP safety project** (see deferred list above).

## Open decisions

- Project name
- Which offline model to ship with Ollama
