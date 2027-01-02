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

If the brain doesn't start, the window shows the last lines that it printed, to copy.

The development port, 1420, is fixed because the brain only accepts requests from known addresses. If you change it, change `ALLOWED_ORIGINS` in the brain's `server.py` too.

## Checks

```bash
npm run lint
npm run typecheck
npm test
npm run build
```

After a change in `src-tauri/`, also run `cargo fmt --check` and `cargo clippy` there.

## The packaged app

It works without Python on the computer, because it brings its own. To build it, on the oldest distribution it should run on:

```bash
../scripts/build-brain.sh
npx tauri build --config src-tauri/tauri.package.conf.json --bundles deb,rpm
```

`build-brain.sh` puts [a Python that runs from any folder](https://github.com/astral-sh/python-build-standalone) into `src-tauri/brain`, with the brain and the exact dependencies from `brain/requirements-bundle.txt`. It is a folder and not one file, which would have to unpack itself on every start. Nothing sets a library path, so the programs that Tuxly starts, such as `pkexec`, get the same environment as anywhere else. Anthropic's `claude` program is left out, because it isn't ours to pass on. Whoever uses Tuxly with a Claude login installs Claude Code, and the Agent SDK finds it.

The workflow `packaged-app.yml` builds the packages. `scripts/app-test.sh` then uses the real window on Fedora and Ubuntu, with a scripted model. It also checks that no process stays behind after the window was closed, crashed or was killed.

## Layout

- `src/brain.ts`: the requests and messages that go to the brain
- `src/useBrain.ts`: starts the brain and watches that it is still running
- `src/chat.ts`, `src/useChat.ts`: turn the brain's events into the chat on screen
- `src/plan.ts`: follows the steps of a plan
- `src/settings.ts`, `src/useSettings.ts`: the settings, as the brain has them
- `src/useNotice.ts`: what you have to confirm before the first question
- `src/history.ts`, `src/useHistory.ts`: the saved chats in the sidebar
- `src/changes.ts`: how the entries of the activity log are named and marked
- `src/follow.ts`, `src/useFollow.ts`: keep the end of the chat in view
- `src/guide.ts`, `src/guide.css`: the guide from [`docs/guide/`](../docs/guide/README.md)
- `src/components/`: what you see
- `src/styles.css`: all colours and sizes, for light and dark
- `src-tauri/`: the Rust side, which opens the window, starts the brain and opens links of the guide in the browser

Everything on screen comes from the brain. If it doesn't provide a value, the window leaves it out instead of showing a placeholder. The guide is the exception. Its text is built into the app, so it can be read offline and without the brain.

## Links

A link must never load a page in Tuxly's own window, so there is no `href` anywhere. In an answer, a link shows its address and does nothing, because the text comes from a model. In the guide, links to other chapters open them, and links to websites go to the browser through `open_link` in `src-tauri/src/links.rs`. It only opens addresses that are in the guide.

A new chapter in `docs/guide/` shows up by itself. Also add it to `GUIDE` in `links.rs`, or a test fails.

## Showing the activity log

**Changes** in the right panel, `src/components/ChangesPanel.tsx`, shows the newest entries of [the activity log](../docs/architecture.md#the-activity-log), also those of earlier chats. It reads the log again when a change in the chat moves on, and every few seconds while one is going on. The sentence about how a change ended comes from the brain, so the window never decides that. **Export** sends the name of a folder and no path, and the brain makes up the name of the file.

## Approving changes

When the brain wants to change something, the chat shows a card with **Approve** and **Deny**, `src/components/ApprovalCard.tsx`. The window only passes on the decision. The brain checks it, and [the message format](../docs/architecture.md#asking-for-approval) explains how. Rules for the card:

- Text in it is always plain text, and none of it can be out of sight: invisible characters, piles of accents and wide gaps are shown in words, long lines wrap, and a box that scrolls says so. `src/components/PlainText.tsx` has the parts for that, so use them for everything that comes from the brain.
- It never takes the focus by itself, and **Approve** does nothing for a moment after the card appears, so a key or click meant for something else can't approve.
- A card without a decision never stays open when the answer ends.

A plan gets the same card with another body, `src/components/PlanBody.tsx`. Approving it changes nothing yet: each step gets a card of its own, which names the plan and says what is different from it. The card of the plan stays and shows how each step went. The two say different things on purpose. The card of a change has what the tool reported, and the plan has what Tuxly's check found. If the answer ends in the middle, the plan only claims what is known.

A new kind of request needs its fields in `ApprovalRequest` in `src/brain.ts`, and a body in the card.
