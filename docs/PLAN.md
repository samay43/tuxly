# Tuxly — Project Plan

_Last updated: 2026-12-20_

## What it is

Tuxly is a general-purpose AI agent for Linux that can diagnose and fix problems, install and set up software, and keep the system maintained. You talk to it in a desktop chat window (a terminal version comes later).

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
- Suggest Linux alternatives to Windows apps from a curated list, and install the chosen one from the distribution's repositories or Flathub

**Supported distros:** Fedora, Ubuntu / Debian

**Permissions:** user-chosen in settings. Default is "ask before every change". Until the approval flow from Brain upgrades exists, the agent is **read-only**.

**Features**

- Chat history (saved sessions)
- Beginner / expert toggle
- Online / offline indicator (auto-switches)
- System overview panel (distro, hardware, disk, network)
- Basic Approve / Deny card for any change
- "Coming from Windows" learning path: short chapters on files and folders, the terminal, installing software, permissions and dev tools, each linked to official documentation

**Deferred to the OWASP safety project:** permission levels, allowlist review, `pkexec` hardening, persistent audit log, prompt-injection defenses, undo/rollback, dry-run. Basic approvals, root actions and the first allowlists come earlier, in Brain upgrades.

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
| Storage | SQLite (chat history, activity, memory) |
| Packaging | AppImage (offline/USB), `.rpm`, `.deb` |

**Design rule: one brain, many backends.** Tools are defined once. Model backends (Agent SDK, Ollama, Claude API) are swappable and all use the same tools.

## Milestones

- **M1 — Brain in the terminal** (done): Python agent with read-only tools, Agent SDK backend
- **Brain upgrades:** allowlisted commands, memory, approvals and root actions, action tools, multi-step plans, vetted installers, project awareness. Starts after the streaming server (#2) and comes before the rest of M2.
- **M2 — Desktop window:** Tauri + React three-panel UI connected over WebSockets
- **M3 — Offline + online:** Ollama backend, API-key backend, online/offline indicator
- **M4 — Real capabilities:** fix / install / maintain tools for Fedora and Ubuntu, behind the Approve / Deny card, and app alternatives
- **M5 — Packaging:** AppImage, `.rpm`, `.deb`
- **M6 — Coming from Windows:** learning path and a Guide section in the app

→ Then the **OWASP safety project** (see deferred list above).

### Brain upgrades: decisions

Tuxly should be a real assistant for Linux, not only a diagnostic tool. It should understand what the user is working on, remember past work, and set up and fix things on request, always with the user's approval.

- **Root access:** through polkit (`pkexec`). The system shows its own password prompt, so Tuxly never sees, stores or logs the password. The system remembers it for a few minutes (`auth_admin_keep`). Tuxly still asks before every change.
- **Memory:** stored only on this computer: the machine profile, notes on past tasks, and preferences. The user can view and delete all of it. When an online model is in use, the parts needed for an answer are sent to it.
- **Awareness:** Level 2 by default: Tuxly reads a folder only when the user points it there. Level 3 (shell history, running apps, recent errors) is opt-in, off by default, and comes with the Settings page.
- **Installing things:** distribution repositories, Flathub, language package managers (npm, pip, cargo), and a vetted list of official installers and vendor package repositories (starting with Microsoft and Google). Never arbitrary scripts or URLs.

## Open decisions

- Which offline model to ship with Ollama. The comparison isn't finished, see [Offline use](offline.md).
