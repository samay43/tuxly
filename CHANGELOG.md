# Changelog

Notable changes to this project are recorded here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `tuxly serve` command: a local server for the desktop window. It streams answers over a WebSocket and reports on the system over REST, and only accepts connections that have its token.
- Answers are streamed from the model as events: text, tool progress, the finished answer and errors.
- Read-only diagnostic tools and `tuxly ask` command.
- Read-only disk tools: disk usage, largest folders, largest files, disks and partitions, and cleanup candidates.
- Repository skeleton: Python package, tests, CI, documentation and community files.

[Unreleased]: https://github.com/samay43/tuxly/commits/main
