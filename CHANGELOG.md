# Changelog

Notable changes to this project are recorded here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- The top of the window says which model answers: "Online", "Offline" while there is no connection, or "Offline Only" if you chose that. It changes within a few seconds when the connection is lost or comes back.
- Settings page, behind **Settings** at the top of the window: how answers are written, whether the online model may be used or only the one on your computer, and a button that deletes all saved chats after asking. Tuxly still asks before every change; other permission levels are shown as not available yet.
- Tuxly changes to the offline model by itself when there is no connection, and back to the online one when there is, and says so in the chat. What was said with `--offline` is not sent to the online model later, and neither are the notes that Tuxly saved then.
- The system panel shows whether the computer is connected, and how: Wi-Fi with its name, or Ethernet.
- Updates and cleanup, each time after approval. Tuxly lists updates of dnf, apt and Flatpak and installs exactly those that it showed. It can free space by emptying the package cache or the trash, and by removing old kernels, old system logs and unused Flatpak runtimes. It never removes the running kernel and always keeps one more, and an update removes no kernel at all. If `/boot` has no room for a new one, the other updates still work. Tuxly also says which updates wait, and why. It measures how much space was freed and says when a restart is needed, but never restarts. The helper has to be installed again (version 4).
- "Coming from Windows", a guide with five short chapters for programmers who are new to Linux: files, the terminal, installing software, permissions and dev tools. Its commands are run on Fedora and Ubuntu for every change, and its [sources](docs/guide/SOURCES.md) are listed with their licences. **Guide** in the window shows it, also without internet.
- Beginner and expert mode, with a switch at the top of the window. Beginner explains in plain language, expert gives exact commands and short answers. `tuxly ask` and `tuxly chat` use the same choice.
- Activity log: Tuxly notes everything it asks you to approve, with the time, the exact command, your decision and what came of it, also for each step of a plan. It says so when the end of a change is not known, and tells you when something can't be noted. Text that looks like a secret and the content of files are left out. The window shows the newest changes in the right panel. `tuxly activity show` lists everything, and `tuxly activity export` writes it to a text file, as the window can too.
- Disk health: Tuxly can read what a disk reports about itself (SMART), and suggests a backup if there are warning signs. It asks first, because the system then wants your password. It needs `smartctl` from the package `smartmontools`, and the helper has to be installed again.
- Find software by its everyday name, such as "VS Code" or "Zoom". Tuxly says where it comes from, why another source than the distribution is needed, and its version and size. This is the search of Flathub with a wider reach: `search_flathub` is now called `find_software`, and also looks in a short checked list and in the repositories of dnf or apt.
- Use your own Claude API key instead of a login: set `ANTHROPIC_API_KEY`, or put it into a `.env` file in Tuxly's folder. Tuxly says before the first question what is sent and that your API account is charged, and the window waits until you confirm it. `TUXLY_API_MODEL` chooses another model.
- Saved chats: the window lists your earlier chats, and you can read them again, continue or delete them. They are kept in a file on your computer that only you can read. Deleting a chat also removes its text from that file.
- Fix common hardware problems, each time after approval: turn Wi-Fi or Bluetooth on, reconnect the network or a paired Bluetooth device, restart the sound, network or Bluetooth service, choose the sound device, unmute, and use a monitor's recommended resolution (GNOME only). Tuxly checks afterwards whether it helped, and says beforehand when a fix interrupts the network.
- Checks for sound, displays, Bluetooth and drivers. They name devices without a driver, and the package of your distribution that has missing firmware.
- Name a Windows app, and Tuxly says what to use instead on Linux, how it differs, and installs the one you choose after you approve it. The suggestions come from a reviewed list of 70 common apps, and Tuxly says so when an app is not on it.
- Read a project folder that you name in your question: Tuxly sees what kind of project it is, and whether its Python virtual environment is broken. It reads only manifest files such as `package.json` and `pyproject.toml`, never files with secrets, follows no links, and lists every file it read below the answer.
- A reviewed list of 70 common Windows apps with Linux alternatives, how each one differs, and its exact package names.
- Offline answers: with `--offline` or `TUXLY_OFFLINE=1`, `tuxly ask`, `tuxly chat` and `tuxly serve` use a model on your computer through Ollama. Nothing is sent to an online model. [Offline use](docs/offline.md) says which model, why, and what your computer needs.
- Approve or deny changes in the window. A card in the chat shows the exact command, what it does, the model's reason and the risk, and stays there with what came of it. No answer within 10 minutes, Stop, or closing the window means no.
- Plans for requests that need several changes, such as setting up a Python development environment, in the window and in the terminal. Tuxly shows all steps with their risk and how to undo them, asks before each one, checks that it worked, and stops at the first problem. What was done is saved as a note, with how to undo it.
- Install and remove software, each time after approval: system packages with dnf or apt, Flathub apps, and pip, npm and cargo packages for your user. VS Code and Chrome can be installed from their vendors' own repositories.
- Edit config files: Tuxly shows the lines that change, makes a backup first, and remembers where it is.
- Clone git repositories from GitHub, GitLab and Codeberg, create folders, and download files from them. Downloads are never opened or run.
- Follow-up questions: Tuxly remembers the conversation within one chat, in the window and with the new `tuxly chat` command.
- Changes with approval: Tuxly can start, stop, restart, enable or disable a system service. It shows the exact command, what it does and the risk, and does nothing without a `y`.
- A small helper for changes that need root, started through polkit, so the system asks for the password and Tuxly never sees it. It has to be installed separately.
- Local memory: Tuxly remembers what computer it runs on, short notes about past problems, and your preferences. `tuxly memory show` lists everything, and `tuxly memory clear` deletes it.
- `run_readonly` tool: Tuxly can run commands from a reviewed list of read-only ones, for questions about sound, Bluetooth, hardware, packages, logs, the network and developer tools.
- Text that looks like a password, token or key is hidden from tool results before a model sees it.
- Desktop window: ask questions, watch checks and answers as they happen, stop an answer, and see an overview of your system. It follows the system's light or dark setting.
- `tuxly serve` command: a local server for the desktop window. It streams answers over a WebSocket and reports on the system over REST, and only accepts connections that have its token.
- Answers are streamed from the model as events: text, tool progress, the finished answer and errors.
- Read-only diagnostic tools and `tuxly ask` command.
- Read-only disk tools: disk usage, largest folders, largest files, disks and partitions, and cleanup candidates.
- Repository skeleton: Python package, tests, CI, documentation and community files.

### Changed

- Before an installation, the card says which packages don't come from the distribution itself, and shows the version and the size, also for apt and Flathub.
- After installing or removing software, Tuxly looks at the list of installed packages or apps, and reports an error if nothing is different, even if the package manager reported none.
- New config files and downloads get the permissions that your umask allows, instead of always being readable by other users.

### Fixed

- If you stop an answer, a change that was still waiting for another one is remembered as not started, instead of as maybe finished.
- Many accents on one letter can't cover other lines on the card of a change any more.
- The instructions for undoing a change to the boot menu now also rebuild it.
- Removing more packages that the system needs to start, such as the C library or the tools for encrypted disks, is now shown as high risk.
- A new Python environment is not made in a folder that got files while Tuxly was asking.
- The reason for a change is marked as the model's words, so that it can't look like something Tuxly says.
- On Ubuntu, the plan for installing or removing packages no longer leaves out lines with a package name such as `fakeroot`.
- The plan no longer starts with apt's "Solving dependencies..." line.
- Tuxly no longer offers `flatpak info` with the options `--app` and `--runtime`, which Flatpak doesn't have there.
- Badly formed requests from a model, such as a number where a list belongs, no longer stop the answer. The model gets an error and can try again.

[Unreleased]: https://github.com/samay43/tuxly/commits/main
