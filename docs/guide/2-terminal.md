# The terminal

You can use Linux without a terminal. But most instructions for programmers use one, because the same command works on many computers.

The terminal is only the window, like Windows Terminal. The program inside that reads your commands is the shell. On Windows that is PowerShell or cmd. On Fedora, Ubuntu and Debian it is usually Bash.

To open one, press the Super key (the Windows key), type "terminal" and press Enter. On Ubuntu, Ctrl+Alt+T works too.

## What you see

```text
you@computer:~$
```

This is the prompt. It shows your name, the computer's name and the folder you are in. `~` is your home folder. Instructions on websites often start a command with `$`. Don't type that sign. A `#` in its place means that the command needs administrator rights.

A command has up to three parts:

```bash
ls -l /etc
```

- `ls` is the program: list files.
- `-l` is an option: show details. Windows often uses `/` for options, Linux uses `-` or `--`.
- `/etc` is what it works on.

Upper and lower case matter here too, so `LS` doesn't work.

## Keys that save time

| Key | What it does |
|---|---|
| Tab | Completes a command or file name. Press it twice to see all matches. |
| Up arrow | Brings back earlier commands |
| Ctrl+R | Searches in earlier commands |
| Ctrl+C | **Stops the running command.** It doesn't copy. |
| Ctrl+Shift+C and Ctrl+Shift+V | Copy and paste |

> **Careful:** a command from a website runs with all your rights. Paste only what you understand. You can ask Tuxly what a command does before you run it.

## Getting help

Most commands explain their options with `--help`. `man` opens the full manual: scroll with the arrow keys, and press `q` to leave.

```bash
ls --help
man ls
```

## Names with spaces, and many files at once

Make a practice folder with a few files. If `mkdir` says that the folder exists, stop and choose another name in all the commands below. Otherwise you would change and delete your own files.

`touch` makes empty files.

```bash
mkdir tuxly-practice
cd tuxly-practice
touch "shopping list.txt" todo.txt photo.jpg
```

A space separates the parts of a command. So a name with a space needs quotes, as in PowerShell.

```bash
ls "shopping list.txt"
```

`*` stands for any text. The shell replaces it with the matching names before the command starts. So `echo` shows you what a command would get:

```bash
echo *.txt
```

> **Careful:** try a pattern with `echo` before you use it with `rm`. One space too many, as in `rm * .txt`, means every file in the folder.

## Connecting commands

`|` sends the output of one command to the next, as in PowerShell. PowerShell passes objects. Linux passes plain text, so tools that search and count text are used a lot.

> **Careful:** `>` writes the output to a file, and empties the file first if it exists. `>>` keeps what is in it, and adds to the end.

| What you want | Linux command |
|---|---|
| Count the entries in a folder | `ls /etc \| wc -l` |
| Show only lines that contain a word | `ls /etc \| grep host` |
| Write the output to a file | `ls /etc > list.txt` |
| Add to the end of a file | `echo "the end" >> list.txt` |
| Read a long file, `q` to leave | `less list.txt` |
| Search in files, also in folders below | `grep -r "the end" .` |

## Editing a file

`nano` is a small editor in the terminal. Ctrl+O and Enter save the file, and Ctrl+X closes it.

```bash
nano todo.txt
```

If you land in an editor called Vim by accident, press Esc, type `:q!` and press Enter to leave without saving.

## Variables

`$NAME` reads a variable. In PowerShell this is `$env:NAME`, in cmd `%NAME%`.

```bash
echo "$HOME"
export EDITOR=nano
echo "$EDITOR"
echo "$PATH"
```

`PATH` is the list of folders in which the shell looks for programs. It is separated by `:` instead of `;`. The folder you are in is not on it. To run a program from there, write `./` before its name.

`export` lasts until you close the terminal. To keep a variable, add the line to the file `~/.bashrc`. Bash reads it in every new terminal. Tuxly can edit that file for you. It shows you the change first, and makes a backup.

Tidy up:

```bash
cd ~
rm -r -I tuxly-practice
```

## Official documentation

- [Bash manual](https://www.gnu.org/software/bash/manual/html_node/index.html): [redirecting output](https://www.gnu.org/software/bash/manual/html_node/Redirections.html), patterns, variables and more
- [The Linux command line for beginners](https://ubuntu.com/desktop/docs/en/latest/tutorial/the-linux-command-line-for-beginners/), a longer tutorial from Ubuntu. Most of it works on Fedora too.
- [The pipeline in PowerShell](https://learn.microsoft.com/en-us/powershell/scripting/learn/ps101/04-pipelines), from Microsoft, to compare
