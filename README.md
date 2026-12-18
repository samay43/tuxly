<div align="center">

# Tuxly

**An AI agent that fixes, sets up and maintains your Linux system — even offline.**

[![CI](https://github.com/samay43/tuxly/actions/workflows/ci.yml/badge.svg)](https://github.com/samay43/tuxly/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Status: early development](https://img.shields.io/badge/status-early%20development-orange)

</div>

<!-- demo GIF goes here -->

> [!NOTE]
> Tuxly is in early development. This repository is a skeleton for now, and everything described below is planned.

## Why Tuxly

Picture a fresh Fedora install on a laptop whose Wi-Fi driver is missing. You need the internet to find the fix, and you need the fix to get the internet. No cloud-based agent can help, because you can't reach it. Tuxly is being built for that moment: an agent that can run on the machine itself, with a local model, and use a stronger online model once you're connected.

## Features

Nothing here works yet. 🚧 means planned.

- 🚧 **Diagnose and fix problems** with Wi-Fi, sound, display, Bluetooth, drivers and boot
- 🚧 **Install and set up software** by asking for it in plain language
- 🚧 **Maintain the system** with updates, disk cleanup and health checks
- 🚧 **Work offline** with a local model, and switch to an online one when available
- 🚧 **Ask before every change** with an Approve / Deny card showing the command and its risk
- 🚧 **Beginner and expert modes** for plain explanations or exact commands
- 🚧 **System overview** of your distribution, hardware, disk and network
- 🚧 **Chat history** saved on your machine

## How it works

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

**Coming soon.** There is nothing to install yet.

To work on the brain, you need Python 3.11 or newer:

```bash
git clone https://github.com/samay43/tuxly.git
cd tuxly/brain
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## Contributing

Ideas, bug reports and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Security

Please report vulnerabilities privately. [SECURITY.md](SECURITY.md) explains how.
