# Setting up dev tools

On Windows, each language has its own installer. Here most of them are packages, and they update with the rest of the system. If you have used WSL, you know most of this already: only the Windows around it is gone.

## Git and a compiler

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Install Git, a C and C++ compiler and `make` | `sudo dnf install git gcc gcc-c++ make` | `sudo apt install git build-essential` |

Many packages in other languages need the compiler too, so it is worth having.

Tell Git who you are. Use your own name and address:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
git config --global init.defaultBranch main
```

Windows ends lines in text files with two characters, Linux with one. Git for Windows often changes them for you, with the setting `core.autocrlf` at `true`. Don't copy that setting to Linux. `input` is the right value here. It only repairs Windows line endings when you commit:

```bash
git config --global core.autocrlf input
git config --global --list
```

A shell script with Windows line endings fails with strange errors, such as "bad interpreter".

## A key for GitHub

An SSH key lets you push without typing a password. This makes one:

```bash
ssh-keygen -t ecdsa -b 384 -C "you@example.com"
```

Press Enter to accept the suggested place, and choose a passphrase that protects the key.

> **Careful:** if it says that the file already exists, answer `n`. Otherwise your old key is overwritten, and you lose access wherever you use it.

There are two files now. Copy the text of the public one, which ends in `.pub`, into your settings on GitHub:

```bash
cat ~/.ssh/id_ecdsa.pub
```

The other file, `~/.ssh/id_ecdsa`, is private. Never send it to anyone, and never add it to a repository.

## Python

The command is `python3`. The system itself uses this Python, so leave it alone: don't remove it, and don't install packages into it. Give each project its own environment instead, as you may know from Windows.

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Install what environments need | `sudo dnf install python3 python3-pip` | `sudo apt install python3-venv python3-pip` |

If `mkdir` says that the folder exists, choose another name.

```bash
mkdir my-python-app
cd my-python-app
python3 -m venv .venv
source .venv/bin/activate
pip install requests
pip list
deactivate
cd ~
```

Instead of the `source` line, Windows has `.venv\Scripts\activate`. Until `deactivate`, `python` and `pip` are the ones in `.venv`. Don't commit that folder, and don't move it. You can always make it again.

If `pip` says "externally managed environment", you are outside of an environment. Make one. Don't use `--break-system-packages`, because it can break programs that belong to the system.

## Node.js

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Install Node.js and npm | `sudo dnf install nodejs nodejs-npm` | `sudo apt install nodejs npm` |

```bash
node --version
mkdir my-node-app
cd my-node-app
npm init -y
npm install lodash
ls node_modules
cd ~
```

This works as on Windows. The packages go into `node_modules` in your project. Don't use `sudo npm install`.

The version in the repositories can be older than the newest one. If a project needs another version, look at [the download page of Node.js](https://nodejs.org/en/download).

## Other languages

| Language | Fedora | Ubuntu and Debian |
|---|---|---|
| .NET 10 | `sudo dnf install dotnet-sdk-10.0` | `sudo apt install dotnet-sdk-10.0` |
| Java | `sudo dnf install java-latest-openjdk-devel` | `sudo apt install default-jdk` |
| Go | `sudo dnf install golang` | `sudo apt install golang` |
| Rust | `sudo dnf install rust cargo` | `sudo apt install rustc cargo` |

Debian doesn't have .NET in its own repositories. [Microsoft's page](https://learn.microsoft.com/en-us/dotnet/core/install/linux) says how to add it.

## An editor

Visual Studio itself doesn't run on Linux, but Visual Studio Code does. [Its page for Linux](https://code.visualstudio.com/docs/setup/linux) has the packages, and Tuxly can install it for you. Then this opens the current folder, as on Windows:

```bash
code .
```

## With Tuxly

Ask for example: "Set up a Python development environment in ~/Projects/demo". Tuxly shows you all steps as a plan first. It then asks before each one, checks that it worked, and says how to undo it.

## Official documentation

- [Setting up Git for the first time](https://git-scm.com/book/en/v2/Getting-Started-First-Time-Git-Setup) and [line endings](https://git-scm.com/book/en/v2/Customizing-Git-Git-Configuration), from the book Pro Git
- [Making an SSH key](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/generating-a-new-ssh-key-and-adding-it-to-the-ssh-agent?platform=linux), from GitHub
- [Virtual environments in Python](https://docs.python.org/3/library/venv.html), and [why pip refuses to change the system's Python](https://packaging.python.org/en/latest/specifications/externally-managed-environments/)
- [Installing npm packages](https://docs.npmjs.com/downloading-and-installing-packages-locally)
- [.NET on Linux](https://learn.microsoft.com/en-us/dotnet/core/install/linux)
- [Visual Studio Code on Linux](https://code.visualstudio.com/docs/setup/linux)
