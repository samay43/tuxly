<div align="center">

# Tuxly

**An AI agent that fixes, sets up and maintains your Linux system — even offline.**

[![CI](https://github.com/samay43/tuxly/actions/workflows/ci.yml/badge.svg)](https://github.com/samay43/tuxly/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Status: early development](https://img.shields.io/badge/status-early%20development-orange)

</div>

<!-- demo GIF goes here -->

> [!NOTE]
> Tuxly is in early development. So far it can look at your system and answer questions, in a window or from the terminal, using an online model or a model on your own computer. Everything marked 🚧 below is planned.

## Why Tuxly

Picture a fresh Fedora install on a laptop whose Wi-Fi driver is missing. You need the internet to find the fix, and you need the fix to get the internet. No cloud-based agent can help, because you can't reach it. Tuxly is being built for that moment: an agent that can run on the machine itself, with a local model, and use a stronger online model once you're connected.

## Features

✅ means available, 🚧 means planned.

- ✅ **Check the system** with read-only tools for network status, recent logs, services and a system overview, in the window or through `tuxly ask`
- ✅ **Explain disk space** with read-only tools for disk usage, the largest folders and files, partitions, and what could be cleaned up
- ✅ **Look into sound, Bluetooth, hardware and packages** with a [reviewed list](brain/src/tuxly_brain/tools/allowlist.yaml) of read-only commands
- ✅ **Remember this computer** and past problems, in a file that stays on your machine
- ✅ **Make changes after you approve them** in the window or the terminal, each with the exact command, what it does and its risk:
  - find software by its everyday name, install and remove it: dnf, apt, Flathub, pip, npm and cargo, plus VS Code and Chrome from their vendors
  - start, stop and restart services
  - edit some config files, with a backup, and undo it
  - clone git repositories, create folders and download files in your home folder
- ✅ **Have a conversation** with follow-up questions, in the window or with `tuxly chat`
- ✅ **Fix common problems** with the network, sound, Bluetooth and, on GNOME, displays, and find missing drivers
- 🚧 **Diagnose and fix problems** with boot
- ✅ **Carry out a plan** for bigger requests, such as setting up a development environment: you see all steps first, and Tuxly asks before each one, checks it, and stops if something goes wrong
- ✅ **Maintain the system** with updates, a cleanup that frees disk space, and the health report of a disk
- ✅ **Work offline** with a model on your computer, through [Ollama](docs/offline.md)
- 🚧 **Switch by itself** between the offline and the online model
- ✅ **Beginner and expert modes** for plain explanations or exact commands. Beginner is the default, and both have the same tools and safety rules
- ✅ **System overview** of your distribution, hardware and disks, next to the chat
- ✅ **Chat history** saved on your machine, to read again, continue or delete in the window
- ✅ **Activity log** of everything Tuxly asked you to approve: when, the exact command, your decision and what came of it
- ✅ **[Coming from Windows](docs/guide/README.md)**, a short guide for programmers who are new to Linux, also in the window and offline

## How it works

This is the planned design. Today, you choose between the online and the offline model when you start Tuxly.

You type a request in the desktop window, which passes it to a Python service on your machine, the brain. The brain asks a model what to do, runs tools to inspect the system, and streams the answer back. Tools are defined once, so they behave the same whichever model is in use.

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

**There is no version for users yet.** Packages that include the offline model are planned.

### Developer setup

This setup is for working on Tuxly only. It uses the developer's own local Claude login for testing, or [your own API key](#your-own-api-key).

You need Fedora, Ubuntu or Debian, Python 3.11 or newer, and an internet connection.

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

Tuxly checks your system, explains what it found and suggests a fix. Questions about folder sizes can take a minute. For follow-up questions, use a chat:

```bash
tuxly chat
```

**Without internet:** add `--offline` to `tuxly ask`, `tuxly chat` or `tuxly serve`, or set `TUXLY_OFFLINE=1`. Then a model on your computer answers, and Tuxly never switches to the online one by itself. It is slower and makes more mistakes, and it has to be downloaded while you still have internet. [Offline use](docs/offline.md) explains the setup and what your computer needs.

**What it can change:** software, services, some config files, and folders, repositories and downloads in your home folder. It shows you exactly what would happen first and does nothing unless you press **Approve** in the window or type `y` in the terminal. For anything else it shows you the command to run yourself. Changes that need an administrator, such as dnf, apt and services, need [one more setup step](brain/README.md#setting-up-changes-that-need-root).

**What it refuses:** running install scripts or downloaded files, system-wide pip and npm, software repositories that are not on its short list, `http://` addresses, websites that are not on its list, and changing files outside your home folder apart from a few system settings.

**What leaves your machine:** with `--offline`, your questions and the results of the checks stay on your computer. With the online model, your question and the results of the checks, which can include log lines, IP addresses, hardware names, installed packages, Bluetooth devices, network connection names, the names of your folders and large files, any folder or config file you ask about, parts of the files of a project that you name, and Tuxly's notes about earlier problems, are sent to Claude to produce the answer. Within one chat, the earlier messages and results are sent again with each question. Searching for apps sends the search words to flathub.org. Looking for updates asks Flathub and the other sources of your software for their public lists, without a question first. Tuxly hides text that looks like a password, token or key first, but it can't recognise every secret.

**What Tuxly remembers:** one file, `~/.local/share/tuxly/memory.db`, that only your user account can read. It holds:

- a profile of the computer: distribution, model, processor, memory, graphics, network chips and drive layout
- short notes about problems it looked into, files it edited and plans it carried out, with where the backup is or how to undo them
- beginner or expert mode, and other preferences you state in a question

Passwords, keys and the contents of files are not meant to be stored. Notes are limited to one line, and text that looks like a secret is hidden first. The file stays on your computer, but when Tuxly uses its memory to answer a question, those parts are sent to the online model like any other result. See everything with `tuxly memory show`, and delete it with `tuxly memory clear`. Old versions of files that Tuxly edited are in `~/.local/share/tuxly/backups`, where only your user account can read them. They can have everything in them that was in the file. Tuxly deletes them after 100 days, when it edits a file again. For files of the system, there is another backup in `/var/backups/tuxly`, which only root can read.

**What Tuxly saves of your chats:** in the window, your questions, the answers, which checks ran, and every change you were asked about with what came of it. A change to a config file includes the lines that changed. What the checks returned is not saved. This is a second file, `~/.local/share/tuxly/chats.db`, that only your user account can read, and text that looks like a secret is hidden first. Deleting a chat in the window removes its text from that file. Copies elsewhere, such as in your own backups, stay. If you continue an old chat with the online model, what was said in it is sent again. Chats in the window stay until you delete them. Chats in the terminal are not saved.

**What Tuxly logs:** everything it asks you to approve is noted in `~/.local/share/tuxly/activity.db`: the time, the exact command, your decision and what came of it. That includes changes you said no to, changes that failed, and every step of a plan. Reading the health of a disk is noted too, with what the disk reported, and marked as read and not as a change. If Tuxly or the computer stops in the middle of a change, the log says that the end is not known. It is a file of its own that only your user account can read, so it stays when you clear the memory or delete a chat. Text that looks like a secret is hidden before it is saved, and the lines of edited files are left out. Tuxly doesn't send the log to a model. The last 2,000 changes and plans are kept, and older ones are deleted. The window shows the newest ones under **Changes** and can write all of them to a text file. In the terminal, see them with `tuxly activity show`, and write them to a file with `tuxly activity export ~/tuxly-activity.txt`. To delete it, close Tuxly and remove the file, and the folder `backups` next to it with the old versions of your files. After that, Tuxly can't undo those changes any more.

**Undo:** for 90 days, Tuxly can put a config file back as it was before it changed it. Choose the change under **Changes** in the window and then **Undo…**, or run `tuxly activity undo`. You see what would change and decide, like for any other change, and Tuxly warns you if the file was changed again since. For other changes, such as installed software, Tuxly says before you decide how you can undo them, or that it isn't possible.

<a id="your-own-api-key"></a>**Your own API key:** with a key for the Claude API, you need no other login. Create one at [platform.claude.com](https://platform.claude.com), and either set `ANTHROPIC_API_KEY` or put this line into a file called `.env` in the `tuxly` folder, which Git ignores:

```bash
ANTHROPIC_API_KEY=your-key
```

`chmod 600 .env` keeps other users of the computer from reading it, and Tuxly warns you in the terminal if they could. If there is a key, Tuxly uses it instead of the login, and says so before it sends anything: in the terminal, and in the window, where you have to confirm it once each time Tuxly starts. **Every answer is charged to your API account**, and one question can take several requests. There is no spending cap in Tuxly yet, so set a limit at [platform.claude.com](https://platform.claude.com). The key is only sent to the Claude API. It isn't shown, logged or saved by Tuxly, and never reaches the window.

The model is `claude-opus-5-6`, which costs about $4 per million tokens read and $20 per million written (December 2026, see [the price list](https://platform.claude.com/docs/en/about-claude/pricing)). It is one of the models for which Anthropic requires that what is sent is kept for 30 days. To use a cheaper or another model, set `TUXLY_API_MODEL`, for example to `claude-haiku-5-5`.

**Desktop window:** [the app's README](app/README.md) explains how to set it up and start it.

**Local server:** `tuxly serve` starts the server that the desktop window uses. It listens on your machine only and prints its port and a one-time token. [The brain's README](brain/README.md#trying-the-server) shows how to try it by hand.

To work on Tuxly itself, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributing

Ideas, bug reports and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Security

Please report vulnerabilities privately. [SECURITY.md](SECURITY.md) explains how.
