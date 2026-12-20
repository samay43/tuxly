# Changelog

Notable changes to this project are recorded here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Local memory: Tuxly remembers what computer it runs on, short notes about past problems, and your preferences. `tuxly memory show` lists everything, and `tuxly memory clear` deletes it.
- `run_readonly` tool: Tuxly can run commands from a reviewed list of read-only ones, for questions about sound, Bluetooth, hardware, packages, logs, the network and developer tools.
- Text that looks like a password, token or key is hidden from tool results before a model sees it.
- `tuxly serve` command: a local server for the desktop window. It streams answers over a WebSocket and reports on the system over REST, and only accepts connections that have its token.
- Answers are streamed from the model as events: text, tool progress, the finished answer and errors.
- Read-only diagnostic tools and `tuxly ask` command.
- Read-only disk tools: disk usage, largest folders, largest files, disks and partitions, and cleanup candidates.
- Repository skeleton: Python package, tests, CI, documentation and community files.

[Unreleased]: https://github.com/samay43/tuxly/commits/main
