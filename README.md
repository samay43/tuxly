<div align="center">

# Tuxly

**An AI agent that fixes, sets up and maintains your Linux system — even offline.**

[![CI](https://github.com/samay43/tuxly/actions/workflows/ci.yml/badge.svg)](https://github.com/samay43/tuxly/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Status: early development](https://img.shields.io/badge/status-early%20development-orange)

</div>

<!-- demo GIF goes here -->

> [!NOTE]
> Tuxly is in early development. So far it can look at your system and answer questions from the terminal, using an online model. Everything marked 🚧 below is planned.

## Why Tuxly

Picture a fresh Fedora install on a laptop whose Wi-Fi driver is missing. You need the internet to find the fix, and you need the fix to get the internet. No cloud-based agent can help, because you can't reach it. Tuxly is being built for that moment: an agent that can run on the machine itself, with a local model, and use a stronger online model once you're connected.

## Features

✅ means available, 🚧 means planned.

- ✅ **Check the system** with read-only tools for network status, recent logs, services and a system overview, through `tuxly ask`
- 🚧 **Diagnose and fix problems** with Wi-Fi, sound, display, Bluetooth, drivers and boot
- 🚧 **Install and set up software** by asking for it in plain language
- 🚧 **Maintain the system** with updates, disk cleanup and health checks
- 🚧 **Work offline** with a local model, and switch to an online one when available
- 🚧 **Ask before every change** with an Approve / Deny card showing the command and its risk
- 🚧 **Beginner and expert modes** for plain explanations or exact commands
- 🚧 **System overview** of your distribution, hardware, disk and network
- 🚧 **Chat history** saved on your machine

## How it works

This is the planned design. Today, `tuxly ask` stands in for the window and only the online model is connected.

You will type a request in the desktop window, which passes it to a Python service on your machine, the brain. The brain asks a model what to do, runs tools to inspect the system, and streams the answer back. Tools are defined once, so they behave the same whichever model is in use.

```mermaid
flowchart LR
    window["React window<br/>(Tauri)"] <-->|WebSocket| brain["Python brain"]
    brain <--> backends{"Model backends"}
    backends <--> ollama["Ollama<br/>offline"]
    backends <--> claude["Claude<br/>online"]
    brain --> tools["Tools"]
    tools --> system["Your Linux system"]
```

The [architecture overview](docs/architecture.md) has more detail.

## Supported distros

Planned for the first version:

- Fedora
- Ubuntu / Debian

## Roadmap

- [ ] **1. Brain in the terminal:** Python agent with read-only tools
- [ ] **2. The window:** three-panel Tauri + React interface connected over WebSockets
- [ ] **3. Offline + online:** local and online model backends, with a connection indicator
- [ ] **4. Real capabilities:** fix, install and maintain tools for Fedora and Ubuntu, behind the Approve / Deny card
- [ ] **5. Packaging:** AppImage, `.rpm` and `.deb`

## Getting started

There is no packaged release yet. You can run the development version from source on Fedora, Ubuntu or Debian.

You need Python 3.11 or newer, an internet connection, and a Claude login on your machine (run `claude` in a terminal, then type `/login`).

```bash
git clone https://github.com/samay43/tuxly.git
cd tuxly/brain
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Then ask a question:

```bash
tuxly ask "why is my wifi not working?"
```

Tuxly checks your system, explains what it found and suggests a fix. It never runs the fix or changes anything itself.

**What leaves your machine:** your question and the results of the checks, which can include log lines, IP addresses and hardware names, are sent to Claude to produce the answer.

**API keys:** you don't need one. If `ANTHROPIC_API_KEY` is set, it is used instead of your login and the API account is charged. Tuxly warns you when that is the case.

To work on Tuxly itself, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributing

Ideas, bug reports and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Security

Please report vulnerabilities privately. [SECURITY.md](SECURITY.md) explains how.
