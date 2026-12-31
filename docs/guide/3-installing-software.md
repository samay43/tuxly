# Installing software

On Windows you often search for a website, download an installer and click through it. On Linux you usually don't. Your distribution has its own collections of software, called repositories. A package manager installs from them, and later updates everything together. `winget` on Windows is similar.

- Fedora's package manager is `dnf`.
- Ubuntu and Debian use `apt`.

A package is a program, or a part of one that others need. The package manager adds the parts that are missing.

## With the mouse

Open **Software** on Fedora, or **App Center** on Ubuntu, and search for the app. On Debian the name depends on the desktop. With GNOME it is **Software**. This works like the Microsoft Store.

## In the terminal

This example installs `tree`, a small program that shows folders as a tree. Go through the table from top to bottom.

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Get the newest list of packages | `dnf` does it by itself | `sudo apt update` |
| Search | `dnf search tree` | `apt search tree` |
| Read about a package | `dnf info tree` | `apt show tree` |
| See what would be installed | `dnf` shows it before it asks | `sudo apt install --simulate tree` |
| Install | `sudo dnf install tree` | `sudo apt install tree` |
| See if it is installed | `dnf list --installed tree` | `apt list --installed tree` |
| Remove | `sudo dnf remove tree` | `sudo apt remove tree` |

`sudo` runs the command as administrator and asks for your password. Chapter 4 explains it.

Both show what they are going to do. But they don't ask in the same way:

- `dnf` always asks. If you only press Enter, that means **no**.
- `apt` asks before it removes something. When you install something, it only asks if it would change more than what you named. Otherwise it starts at once. If you only press Enter, that means **yes**.

So on Ubuntu and Debian, use `--simulate` first when you aren't sure. It changes nothing.

> **Careful:** read the plan. If it removes packages you didn't expect, answer `n`. Removing one package also removes everything that needs it. That can be a large part of your desktop.

## Updates

One command updates the system and all packages. It never restarts the computer by itself.

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Update everything | `sudo dnf upgrade` | `sudo apt upgrade` |
| Remove packages that nothing needs any more | `sudo dnf autoremove` | `sudo apt autoremove` |

On Ubuntu and Debian, run `sudo apt update` first. It only gets the list of what is new, and `sudo apt upgrade` installs it.

Restart soon after an update of the kernel, the core of the system. Until then, the old one keeps running.

## Desktop apps from Flathub

[Flathub](https://flathub.org) is an app store for all distributions. Its apps are called Flatpaks. They often are newer than the ones in the repositories. Most are partly shut off from the rest of the system, which is called a sandbox. On an app's page, look for the mark that says it is verified: then it comes from the app's own developers.

Set it up once. The second row is the same everywhere:

| What you want | Fedora | Ubuntu and Debian |
|---|---|---|
| Install Flatpak | Fedora Workstation has it | `sudo apt install flatpak` |
| Add Flathub | `flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo` | `flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo` |

On Ubuntu and Debian, restart the computer afterwards, so that the apps appear in the menu. Then install an app with the ID from its page on Flathub, here the video player VLC:

```bash
flatpak install flathub org.videolan.VLC
flatpak list
flatpak update
flatpak uninstall org.videolan.VLC
```

`sudo dnf upgrade` and `sudo apt upgrade` don't update Flatpaks. `flatpak update` does. On Fedora, the **Software** app does it too.

Ubuntu has a third kind of package, snaps. App Center shows them first, and they update themselves.

## When you still need a website

Some programs, such as Visual Studio Code and Google Chrome, come from their maker. The maker's page then offers a file for your distribution: `.rpm` for Fedora, `.deb` for Ubuntu and Debian.

> **Careful:** some pages tell you to download a script and run it straight away, with a line such as `curl … | sudo bash`. The script can then do anything to your computer, and you haven't seen what is in it. Look for a package first.

## With Tuxly

Tell Tuxly what you want, for example "install VLC". It can use `dnf`, `apt` and Flathub, and set up Visual Studio Code and Chrome from their makers' own repositories. It shows you the exact change first and does nothing without your yes. It doesn't install snaps.

## Official documentation

- [The dnf manual](https://dnf5.readthedocs.io/en/latest/dnf5.8.html), for Fedora
- [Package management](https://ubuntu.com/server/docs/how-to/software/package-management/) and [installing an application](https://ubuntu.com/desktop/docs/en/latest/how-to/software/install-an-application/), from Ubuntu
- [The apt manual](https://manpages.debian.org/trixie/apt/apt.8.en.html), from Debian
- Setting up Flathub on [Fedora](https://flathub.org/setup/Fedora) and [Ubuntu](https://flathub.org/setup/Ubuntu), and [using Flatpak](https://docs.flatpak.org/en/latest/using-flatpak.html)
