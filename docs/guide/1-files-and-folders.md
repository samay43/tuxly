# Files and folders

On Windows, each drive has a letter. On Linux, there is one tree of folders that starts at `/`, called the root. Everything is somewhere below it, including other drives and USB sticks.

## Where things are

| On Windows | On Linux | What is in it |
|---|---|---|
| `C:\Users\you` | `/home/you` | Your own files. This is your home folder, and `~` is short for it. |
| `C:\Program Files` | `/usr` | Installed programs. The package manager looks after it, so don't change it by hand. |
| `C:\ProgramData` and parts of the registry | `/etc` | Settings for the whole system, mostly in text files |
| `AppData\Roaming` | `~/.config` and `~/.local/share` | Your settings, and data that programs keep for you |
| `AppData\Local\Temp` | `/tmp` | Temporary files. They are usually gone after a restart, so never keep anything here. |
| No direct match | `/var` | Data of the system that changes, such as logs |

A USB stick appears in the file manager, as on Windows. Its folder is below `/run/media` on Fedora, and below `/media` on Ubuntu and Debian.

There is no registry. Most settings are files that you can read, copy and back up.

## What is different about names

- **Upper and lower case matter.** `Notes.txt` and `notes.txt` are two different files. `#include "Utils.h"` finds a file called `utils.h` on Windows, but not here.
- **Paths use `/`**, not `\`.
- **A name that starts with a dot is hidden**, for example `.config`. In the file manager of Fedora and Ubuntu, Ctrl+H shows hidden files.
- **An ending such as `.exe` doesn't make a file a program.** A permission does, as chapter 4 explains.

## Try it

Open a terminal and make a folder to practise in. If `mkdir` says that the folder exists, stop and choose another name in all the commands below. Otherwise you would change and delete your own files.

`echo` prints text, and `>` puts it into a file.

```bash
mkdir tuxly-practice
cd tuxly-practice
echo "Buy milk" > notes.txt
```

PowerShell already knows many of these names, but there they are other names for its own commands. The options are different.

> **Careful:** `cp` and `mv` replace a file that has the new name already, without asking. With `-i` they ask first.

| What you want | In PowerShell | Linux command |
|---|---|---|
| See which folder you are in | `Get-Location` | `pwd` |
| List the files | `Get-ChildItem` | `ls` |
| List hidden files too, with details | `Get-ChildItem -Force` | `ls -la` |
| Show a text file | `Get-Content notes.txt` | `cat notes.txt` |
| Copy a file | `Copy-Item notes.txt copy.txt` | `cp notes.txt copy.txt` |
| Rename or move a file | `Move-Item copy.txt old.txt` | `mv copy.txt old.txt` |
| Make a folder | `New-Item -ItemType Directory archive` | `mkdir archive` |
| Copy a folder with everything in it | `Copy-Item -Recurse archive backup` | `cp -r archive backup` |
| Open this folder in the file manager | `explorer .` | `xdg-open .` |

There is an `old.txt` now, so this command asks before it replaces it:

```bash
cp -i notes.txt old.txt
```

## Deleting

In the file manager, Delete moves a file to the trash, which is like the Recycle Bin. In the terminal, this does the same:

```bash
gio trash old.txt
```

> **Careful:** `rm` doesn't use the trash. What it deletes is gone, and there is no undo. With `-r` it deletes a folder and everything in it. Check the name before you press Enter, above all if it contains `*` or a space.

With `-i`, `rm` asks about each file. Answer `y` for yes.

```bash
rm -i notes.txt
```

Go back to your home folder and remove the practice folder. The `-I` option asks once instead of for each file.

```bash
cd ~
rm -r -I tuxly-practice
```

## How full is the disk?

The first command shows the free space on the disk that holds your home folder. The second shows how much each folder in your home folder uses. It leaves out hidden folders such as `.cache`, which can be large too.

```bash
df -h ~
du -sh ~/*
```

You can also ask Tuxly "What's taking up my disk space?". It looks for the largest folders and files, and deletes nothing.

## Official documentation

- [Linux File System Hierarchy](https://uapi-group.org/specifications/specs/linux_file_system_hierarchy/): what each folder is for
- [GNU Coreutils manual](https://www.gnu.org/software/coreutils/manual/html_node/index.html): `ls`, `cp`, `mv`, `rm`, `df`, `du` and more
- [Hidden files](https://help.gnome.org/users/gnome-help/stable/files-hidden.html.en) and [deleting files](https://help.gnome.org/users/gnome-help/stable/files-delete.html.en) in the GNOME file manager
- [Upper and lower case on Windows and Linux](https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity) and [PowerShell's names for commands](https://learn.microsoft.com/en-us/powershell/scripting/learn/shell/using-aliases), from Microsoft
