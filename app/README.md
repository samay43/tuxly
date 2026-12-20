# Tuxly app

The desktop window, built with Tauri, React and TypeScript. It starts the [brain](../brain) and talks to it on `localhost`.

## Setup

You need:

- The brain, set up as described in [its README](../brain/README.md#development-setup). The window runs it from `brain/.venv`.
- Node.js 22.12 or newer.
- Rust and the libraries that Tauri uses. On Fedora:

  ```bash
  sudo dnf install webkit2gtk4.1-devel openssl-devel curl wget file libappindicator-gtk3-devel librsvg2-devel libxdo-devel rust cargo clippy rustfmt
  sudo dnf group install c-development
  ```

  For Ubuntu and Debian, see [Tauri's prerequisites](https://v2.tauri.app/start/prerequisites/).

Then, from this folder:

```bash
npm install
```

## Running

One command starts everything: the page, the window and the brain.

```bash
npm run tauri dev
```

The first start compiles Tauri, which takes a few minutes. To use a brain from somewhere else, set `TUXLY_BRAIN` to the path of its `tuxly` command.

The development port, 1420, is fixed because the brain only accepts requests from known addresses. If you change it, change `ALLOWED_ORIGINS` in the brain's `server.py` too.

## Checks

```bash
npm run lint
npm run typecheck
npm test
npm run build
```

After a change in `src-tauri/`, also run `cargo fmt --check` and `cargo clippy` there.

## Layout

- `src/brain.ts`: the requests and messages that go to the brain
- `src/useBrain.ts`: starts the brain and watches that it is still running
- `src/chat.ts`, `src/useChat.ts`: turn the brain's events into the chat on screen
- `src/components/`: what you see
- `src/styles.css`: all colours and sizes, for light and dark
- `src-tauri/`: the Rust side, which opens the window and starts the brain

Everything on screen comes from the brain. If it doesn't provide a value, the window leaves it out instead of showing a placeholder.
