# Users, permissions and sudo

On Windows, an administrator gets a window that asks "Do you want to allow this app to make changes?". On Linux, `sudo` has that job in the terminal, and a password window has it on the desktop.

## You and root

You work as an ordinary user. You can change the files in your home folder, but not the system. The administrator account is called `root`. It may do everything, and nothing stops it from doing harm.

These commands show who you are and which groups you belong to:

```bash
whoami
id
```

A group gives rights to several users at once. Members of one group may become administrator. Its name differs:

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| See who may use `sudo` | `getent group wheel` | `getent group sudo` |

The first user of a new Fedora or Ubuntu computer is normally in that group. On Debian it depends on the installation: if you set a password for `root` there, `sudo` isn't set up for you. [Debian's page about sudo](https://wiki.debian.org/sudo) says how to add it.

## One command as administrator

Write `sudo` before a command to run it as `root`. The first line prints your name, the second prints `root`.

```bash
whoami
sudo whoami
```

`sudo` asks for **your own** password. On Fedora and Debian, nothing appears while you type it. That is normal. Newer versions of Ubuntu show a star for each character. For a few minutes it won't ask again. This makes it forget at once:

```bash
sudo -k
```

> **Careful:** `sudo` removes the safety net. A wrong `rm` in your home folder costs you files. A wrong `sudo rm` can cost you the system. If a command fails with "Permission denied", first ask yourself why. Don't just repeat it with `sudo`.

Use `sudo` to install software and to change system settings. Don't use it for your own files, for `pip` or `npm`, or to start an editor or browser.

## Who may do what with a file

Windows keeps a list of users and rights for each file. Linux has a simpler system: each file has an owner and a group, and three sets of rights.

Make a folder with a small script to look at. If `mkdir` says that the folder exists, stop and choose another name in all the commands below. Otherwise you would change and delete your own files.

The first line of a script says which program runs it.

```bash
mkdir tuxly-practice
cd tuxly-practice
echo '#!/bin/bash' > hello.sh
echo 'echo "Hello from a script"' >> hello.sh
ls -l hello.sh
```

You see something like this:

```text
-rw-r--r-- 1 you you 39 Dec 29 10:15 hello.sh
```

After the first character come three groups of three: `rw-` for the owner, `r--` for the group, `r--` for everyone else. The two names are the owner and the group.

| Letter | For a file | For a folder |
|---|---|---|
| `r` | Read it | List what is in it |
| `w` | Change it | Create and delete files in it |
| `x` | Run it as a program | Go into it and use what is inside |

A `-` means that this right is missing.

## Making a file a program

On Windows, the ending `.exe` or `.bat` makes a file run. Here it is the `x`. `chmod` changes the rights, and `u+x` means: the owner (user) also gets `x`.

```bash
chmod u+x hello.sh
./hello.sh
```

Instructions often use numbers instead. Add 4 for `r`, 2 for `w` and 1 for `x`, once for each of the three groups:

| Number | Rights | Often used for |
|---|---|---|
| `644` | `rw-r--r--` | Ordinary files |
| `755` | `rwxr-xr-x` | Programs and folders |
| `600` | `rw-------` | Private files, such as keys |

```bash
chmod 600 hello.sh
ls -l hello.sh
```

> **Careful:** `chmod 777` lets everyone change a file. It hides a problem instead of solving it. Never use `chmod -R` or `chown -R` on `/` or on system folders. The system may not start any more.

## A file in your home folder that you can't change

This happens when a program ran with `sudo` and left a file that belongs to `root`. `chown` gives it back to you:

```bash
sudo touch from-root.txt
ls -l from-root.txt
sudo chown "$USER" from-root.txt
ls -l from-root.txt
```

The last command still shows `root` as the group. That doesn't matter here: you are the owner again, so you can change and delete the file.

Tidy up:

```bash
cd ~
rm -r -I tuxly-practice
```

## With Tuxly

Tuxly itself runs as an ordinary user. When a change needs an administrator, it shows you the exact change first. If you say yes, the system asks for your password in its own window. Tuxly never sees it.

## Official documentation

- [File permissions](https://www.gnu.org/software/coreutils/manual/html_node/File-permissions.html) and [what each right means](https://www.gnu.org/software/coreutils/manual/html_node/Mode-Structure.html), in the GNU Coreutils manual
- [The sudo manual](https://www.sudo.ws/docs/man/sudo.man/). Ubuntu uses [sudo-rs](https://github.com/trifectatechfoundation/sudo-rs) since version 25.10, a new program with the same name and nearly the same options.
- [User management](https://ubuntu.com/server/docs/how-to/security/user-management/), from Ubuntu
- [sudo on Debian](https://wiki.debian.org/sudo)
