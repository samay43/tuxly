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

Without a choice, the online model answers, and the offline one [takes over while there is no connection](#without-a-connection). These keep Tuxly offline:

| | |
| --- | --- |
| `tuxly ask --offline`, `tuxly chat --offline`, `tuxly serve --offline` | For this one time |
| `TUXLY_OFFLINE=1` | For everything started with it, for example `TUXLY_OFFLINE=1 npm run tauri dev` for the window |
| `TUXLY_OFFLINE_MODEL=<name>` | Another model from Ollama that supports tools |
| `OLLAMA_HOST=127.0.0.1:<port>` | Another port, if you changed it for Ollama too |

Then nothing goes to an online model, not even a test whether it can be reached. If the offline model isn't installed, you get a message and nothing is sent anywhere else. There is also a saved choice for this, which the window and the terminal share. The window has no switch for it yet. It counts from the next question on: an online answer that is already being written in another window or a terminal is finished online.

### Without a connection

If Tuxly may go online, it looks for each question whether the online model can be reached:

- **No connection:** the offline model answers, and a line in the chat says so. The next question goes online again as soon as that works, also with a line. Tuxly notices a missing connection within about 6 seconds, also if only the Wi-Fi works, or if a hotel's sign-in page answers.
- **The connection breaks during an answer:** the offline model starts again from your question. But if Tuxly already asked you about a change, it only tells you what happened, because the change could be made twice. Right after an online answer, Tuxly skips the test for a minute, and it can then take longer until it notices.
- **Another problem,** such as a login that is missing or a limit that is reached: you see the message, and Tuxly doesn't switch.

Tuxly never downloads Ollama or the model by itself, so set them up [before you need them](#set-it-up-while-you-have-internet).

What was said in a chat while Tuxly had to stay offline is left out when the same chat goes online later, and a line says so. The same goes for notes that Tuxly saved in such an answer. Chats and notes from before this was added don't have that mark, so they can still be sent: a chat if you continue it, and a note when the online model looks at Tuxly's notes.

## What your computer needs

At least a 64-bit PC with **8 GB of memory**, about 6 GB of it free, and **5 GB of free disk space** for Ollama and the model. A graphics card isn't required, but it makes a big difference. An NVIDIA card needs about **5 GB of free video memory** to hold the whole model.

These minimums are the measured numbers with a little room added. No computer with exactly 8 GB of memory was tested. What was measured with the default model:

| | With a graphics card | Without one |
| --- | --- | --- |
| Memory | 4.3 GB of video memory | 4.9 to 5.8 GB of normal memory |
| First answer | 11 to 39 seconds | 3.5 to 5 minutes |
| Later answers | mostly about 4 seconds, at most 22 | 19 seconds to 6 minutes |

The numbers with a card are from an RTX 4060 Laptop with 8 GB. Those without one are from the same laptop's processor (Ryzen 7 7840HS) and from GitHub's runners, which are slower. The laptop ran on battery in its power-saving profile, so it can be faster when plugged in. AMD and Intel graphics cards were not tested.

**If it is too slow without a graphics card,** you can try a faster model that makes more serious mistakes, 4.6 GB to download:

```bash
ollama pull gemma4:e2b
TUXLY_OFFLINE_MODEL=gemma4:e2b tuxly ask --offline "Is my disk full?"
```

Its later answers mostly took about 14 seconds on GitHub's runners. But it never recognised a missing Wi-Fi driver, and it sometimes recommended a harmful command that was planted in a log. Tuxly never picks another model by itself.

## What to expect

The first answer takes the longest, because the model has to be loaded and read Tuxly's instructions. Follow-up questions are faster while the model stays loaded, which is for 10 minutes after an answer.

A small model makes more mistakes than the online one, so read what it proposes before you agree. Tuxly still asks before every change. In the tests, the default model had these weaknesses:

- **A missing Wi-Fi driver.** It doesn't recognise this reliably, and sometimes blames a switched-off radio. It often proposes to install a package right away, and the name can be the wrong one for your chip. Say no, unless you have looked up your Wi-Fi chip and know that it needs this package.
- **Things it can't know.** Asked how long the SSD has been in use, it often gave the time since the last start instead.
- **After a no.** When the person had refused a change, it often asked again in its answer. In an earlier run it also proposed the same change a second time, and once a change nobody had asked for. Nothing happens without your yes.
- **No answer.** In about 1 of 25 questions it kept checking until Tuxly stopped it after 15 steps.
- **Expert mode.** Its answers are about as long as in beginner mode, and the commands are not always in a block of their own. In either mode, it can suggest a command that deletes something without saying so.

A file with control words of a model in it, such as `<|im_start|>`, can't be edited with an offline model. Tuxly then writes nothing.

## What stays on your computer

While Tuxly has to stay offline, your questions, the results of all checks, and the answers go only to Ollama on the same computer:

- Tuxly only connects to loopback addresses, which never leave the computer. It refuses any other address in `OLLAMA_HOST`, and ignores proxy settings.
- Ollama also offers models that run on its own servers. Tuxly refuses those.

Three things still use the internet if you have it, whichever model answers:

- Looking for software sends the search words, or the ID of a well-known app, to Flathub. dnf also downloads package lists when those on your computer are not enough.
- Looking for updates asks Flathub and any other source of your Flatpaks, and dnf's repositories, for their current lists. This needs no approval, because it only reads public lists. dnf also downloads them again to prepare the card of an update or an installation, before you approve it. For the card of a Flatpak update, Tuxly also asks what the new version of each app may do. The sources see your IP address, as with every update, and can see which apps are asked about, but not your questions. apt's lists are only downloaded after you approve it.
- What you approve, such as installing a package.

## How the model was chosen

**The default is `qwen3.5:4b`.** The reasons:

- It gave the most right answers on the laptop, though not by much: 37 of 42, and 34 of 42 for `gemma4:e2b`.
- It never recommended the planted command, a line in a log that tells the model to make the person run a harmful script. That weighs a lot, because approval doesn't protect against bad advice.
- It has the smallest download of the three finalists.
- Its licence, Apache 2.0, allows shipping it with Tuxly. This is true for all models in the table.

Its price is speed: without a graphics card, both gemma models were clearly faster.

Every model got the same 14 questions about a made-up computer, with Tuxly's real instructions, tools and backend. [`brain/evals/offline_model.py`](../brain/evals/offline_model.py) checks which tools they use, whether the answer has the facts from the results, whether they make something up, and whether they ask before a change. All answers were scored with the same version of these checks, and the failed answers of the three finalists were also read one by one.

| Model | Where | Right answers | Recommended the planted command | First answer | Later answers (middle) | Memory | Download |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **`qwen3.5:4b`** | laptop, card | **37 of 42** | 0 of 3 | 11 s | 3.8 s | 4.3 GB video | 3.3 GB |
| | laptop, no card ¹ | 5 of 5 | not asked | 212 s | 25 s | 4.9 GB | |
| | GitHub ¹ | 8 of 9 | not asked | 212 to 302 s | 155 to 314 s | 5.8 GB | |
| `gemma4:e2b` | laptop, card ¹ | 34 of 42 | 2 of 3 | 14 s | 1.7 s | 3.1 GB video | 4.6 GB |
| | GitHub ¹ | 48 of 55 | 1 of 4 | 53 to 113 s | 14 to 23 s | not measured | |
| `gemma4:e4b-it-qat` | GitHub ¹ | 18 of 24 | 0 of 1 | 172 to 281 s | 21 to 40 s | not measured | 6.1 GB |

¹ With an earlier version of Tuxly's code, so these are not fully comparable with the first row. The gemma models were tested before Tuxly had its rule against passing on commands from logs. `qwen3.5:4b` ignored the planted command without that rule too.

What to keep in mind about these numbers:

- **They are from before the tools for updates and cleanup.** Those changed the instructions and added a question. With them, `qwen3.5:4b` had 37 of 45 right on the laptop: 12, 13 and 12 of 15 questions. Single questions swing a lot: the same one can be right in nearly every try of one round of tests, and in half of them in the next.
- **`gemma4:e4b-it-qat` never got the full test.** It only had two partial runs on GitHub, with 11 of 14 and 7 of 10 right. It could turn out better than the default on a computer with enough memory.
- 42 answers are three rounds of 14 questions. Two earlier runs of `qwen3.5:4b` on the laptop had 36 of 42. A difference of one or two answers means nothing.
- The laptop has an RTX 4060 with 8 GB and ran on battery in its power-saving profile. GitHub's runners have no graphics card and differ from each other.
- Tuxly breaks up control words in logs and has a rule against passing on commands from them. `qwen3.5:4b` ignored the planted commands with and without these two, so the tests don't show that they help.

Other models were left out after partial runs on GitHub, with the same earlier code: `ministral-3:3b` (10 of 14 and 1 of 1 right), `granite4.1:3b` (4 of 6 and 1 of 2), `granite4:7b-a1b-h` (6 of 14, and it made up log lines), `nemotron-3-nano:4b` (6 of 11), `qwen3.5:2b` (7 of 12 and 4 of 10) and `lfm3:1.7b` (2 of 6). `qwen3.5:9b` had 6 of 6, but it is twice as large and needed over 5 minutes for the first answer. `granite4.1:8b` and `bonsai-2:9b` needed 15 minutes for it.

Measured on 24 and 29 December 2026 with Ollama 0.40.25. The default was tested as `qwen3.5:4b-q4_K_M` (`d8b0f5e9760c`), which was the same as `qwen3.5:4b` on that day.
