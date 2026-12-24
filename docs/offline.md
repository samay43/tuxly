# Offline use

Tuxly can answer with a model that runs on your own computer, through [Ollama](https://ollama.com). That matters most when the internet is what's broken.

## Set it up while you have internet

1. **Install Ollama** 0.20 or newer, following [its instructions for Linux](https://ollama.com/download/linux). Tuxly doesn't install it for you yet.
2. **Download the model**, about 3.3 GB.

   ```bash
   ollama pull qwen3.5:4b
   ```

3. **Try it**, best with the network switched off:

   ```bash
   tuxly ask --offline "Is my disk full?"
   ```

If something is missing, Tuxly says what it is and which command helps.

## Choose the offline model

The online model stays the default. These choose the offline one:

| | |
| --- | --- |
| `tuxly ask --offline`, `tuxly chat --offline`, `tuxly serve --offline` | For this one time |
| `TUXLY_OFFLINE=1` | For everything started with it, for example `TUXLY_OFFLINE=1 npm run tauri dev` for the window |
| `TUXLY_OFFLINE_MODEL=<name>` | Another model from Ollama that supports tools |
| `OLLAMA_HOST=127.0.0.1:<port>` | Another port, if you changed it for Ollama too |

Tuxly never switches between the two by itself. If the online model can't be reached, or the offline one isn't installed, you get a message and nothing is sent anywhere else.

## What your computer needs

A 64-bit PC with enough free memory for the model. The default model used up to 5.8 GB on a machine without a graphics card. A graphics card is not required, but answers are much slower without one. The exact minimum will be written here when the model comparison is finished.

## What to expect

The first answer takes the longest, because the model has to be loaded and read Tuxly's instructions. Without a graphics card, that takes minutes. Follow-up questions are faster while the model stays loaded, which is for 10 minutes after an answer.

A small model makes more mistakes than the online one. It sometimes misreads a check or suggests the wrong fix, so read what it proposes before you agree. Tuxly still asks before every change.

## What stays on your computer

With the offline model, your questions, the results of all checks, and the answers go only to Ollama on the same computer:

- Tuxly only connects to loopback addresses, which never leave the computer. It refuses any other address in `OLLAMA_HOST`, and ignores proxy settings.
- Ollama also offers models that run on its own servers. Tuxly refuses those.

Two things still use the internet if you have it, in both modes: searching for apps on Flathub, which sends the search words, and what you approve, such as installing a package.

## How the model was chosen

🚧 The comparison isn't finished, so `qwen3.5:4b` is only the default for now. It is the model used to check that Tuxly answers without a network.

The candidates get the same 14 questions about a made-up computer, several times, with Tuxly's real instructions, tools and backend. [`brain/evals/offline_model.py`](../brain/evals/offline_model.py) checks which tools they use, whether the answer has the facts from the results, whether they make something up, and whether they ask before a change. Memory use, speed, download size and licence count too, and the licence must allow shipping the model with Tuxly.
