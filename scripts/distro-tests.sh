#!/bin/bash
# Runs the brain's tests, its real read-only commands and those of the guide, on Fedora or Ubuntu.
# On Debian, only what updates and cleanup really change.
#
# Only for a container that is thrown away afterwards, because `setup` installs packages. Never for
# one that is kept, such as those of Toolbx and Distrobox. From the repository's folder (the same
# with ubuntu:latest):
#
#   podman run --rm --security-opt label=disable -v "$PWD:/src:ro" fedora:latest \
#     /src/scripts/distro-tests.sh
#
# CI runs the five steps one by one: setup, suite, commands, guide and maintenance.
set -euo pipefail

source=$(cd "$(dirname "$0")/.." && pwd)
user=tuxly-tests
work=/home/$user

# A program of every command in tools/allowlist.yaml and of every other tool. The tests fail if one
# is missing. vlc and fakeroot must not be here: the tests ask what installing them would do.
fedora_packages=(
  # Hardware, disks and the system
  pciutils usbutils util-linux procps-ng btrfs-progs findutils systemd which
  # Sound, Bluetooth, network and apps
  wireplumber pulseaudio-utils bluez iproute NetworkManager systemd-resolved flatpak dbus-daemon
  # pw-dump, and gdctl with the part of GNOME that it talks to
  pipewire pipewire-utils mutter python3-gobject-base
  # Developer tools
  python3 python3-pip nodejs nodejs-npm git-core docker-cli podman gcc make
  java-latest-openjdk-headless rust cargo /usr/bin/ruby php-cli golang
  # For the root helper
  gnupg2 grub2-tools smartmontools
  # dnf needs-restarting
  dnf5-plugins
  # For this script
  tar
)
fedora_guide_packages=(sudo less glib2 openssh-clients)
# Makes the small packages that stand in for kernels. On Ubuntu, dpkg-deb is always there.
fedora_maintenance_packages=(rpm-build)
ubuntu_packages=(
  pciutils usbutils util-linux util-linux-extra procps btrfs-progs findutils systemd debianutils
  wireplumber pulseaudio-utils bluez iproute2 network-manager systemd-resolved flatpak dbus rfkill
  pipewire pipewire-bin mutter mutter-common-bin ubuntu-drivers-common
  python3 python3-pip python3-venv nodejs npm git docker.io podman gcc make
  default-jre-headless rustc cargo ruby php-cli golang-go
  gpg gpg-agent grub2-common smartmontools
  tar
)
# Only for the step maintenance.
debian_packages=(systemd dbus network-manager flatpak python3 python3-venv grub2-common tar)
# sudo-rs is what an installed Ubuntu uses for sudo.
ubuntu_guide_packages=(sudo sudo-rs less libglib2.0-bin openssh-client)

as_user() {
  # Without this shell's variables, so that a CI runner's settings don't matter.
  runuser -u "$user" -- env -i HOME="$work" PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 "$@"
}

# Without these three, nmcli and journalctl stop before they look at all of their options.
start_services() {
  mkdir -p /run/dbus
  dbus-daemon --system --fork
  # It must report on the container's network, and never manage it.
  printf '[keyfile]\nunmanaged-devices=*\n[main]\ndns=none\n' >/etc/NetworkManager/conf.d/99-tests.conf
  NetworkManager
  setsid /usr/lib/systemd/systemd-journald </dev/null >/dev/null 2>&1 &
  timeout 30 sh -c 'until [ -S /run/systemd/journal/stdout ]; do sleep 0.2; done'
  echo "a warning from distro-tests" | systemd-cat -t distro-tests -p warning
  echo "a note from distro-tests" | systemd-cat -t distro-tests -p info
  timeout 30 sh -c 'until journalctl -t distro-tests | grep -q "a note"; do sleep 0.2; done'
  # systemd would do this at startup.
  chgrp -R systemd-journal /run/log/journal
  chmod -R g+rX /run/log/journal
}

setup() {
  # shellcheck source=/dev/null
  . /etc/os-release
  case $ID in
    fedora)
      # A mirror that is too slow is given up after a few seconds, and dnf takes the next one.
      dnf -y --setopt=install_weak_deps=False --setopt=retries=5 --setopt=timeout=10 \
        --setopt=minrate=200k --setopt=max_parallel_downloads=10 install "${fedora_packages[@]}"
      ;;
    ubuntu)
      export DEBIAN_FRONTEND=noninteractive
      # The image keeps apt's lists compressed, unlike an installed Ubuntu. ubuntu-drivers jumps
      # around in them, which then takes minutes.
      echo 'Acquire::GzipIndexes "false";' >/etc/apt/apt.conf.d/zz-tests
      apt-get -o Acquire::Retries=5 update
      apt-get -o Acquire::Retries=5 -y --no-install-recommends install "${ubuntu_packages[@]}"
      ;;
    debian)
      export DEBIAN_FRONTEND=noninteractive
      apt-get -o Acquire::Retries=5 update
      apt-get -o Acquire::Retries=5 -y --no-install-recommends install "${debian_packages[@]}"
      ;;
    *)
      echo "Only Fedora, Ubuntu and Debian are covered, not $ID." >&2
      exit 2
      ;;
  esac
  # Tuxly never runs as root, and this group may read the system's log.
  useradd --create-home --groups systemd-journal "$user"
  # A copy, so that nothing is ever written to the repository.
  tar -C "$source" --exclude=.venv --exclude=__pycache__ -cf - brain docs/guide scripts | as_user tar -C "$work" -xf -
  as_user python3 -m venv "$work/venv"
  as_user "$work/venv/bin/pip" install --quiet --no-cache-dir -e "$work/brain[dev]"
  start_services
  echo "Ready: $PRETTY_NAME with $(as_user "$work/venv/bin/python" --version)"
}

suite() {
  as_user sh -c "cd '$work/brain' && ../venv/bin/pytest"
}

commands() {
  as_user TUXLY_DISTRO_TESTS=1 sh -c "cd '$work/brain' && ../venv/bin/pytest distro_tests"
}

# The commands of docs/guide/. They come last, because they really install and remove packages.
guide() {
  # The programs that every desktop has, but not these images.
  if command -v dnf; then
    dnf -y --setopt=install_weak_deps=False install "${fedora_guide_packages[@]}"
    usermod --append --groups wheel "$user"
  else
    DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends install \
      "${ubuntu_guide_packages[@]}"
    usermod --append --groups sudo "$user"
  fi
  # No one is here to type a password.
  echo "$user ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/zz-tuxly-tests
  chmod 440 /etc/sudoers.d/zz-tuxly-tests
  sudo --version
  as_user TUXLY_DISTRO_TESTS=1 USER="$user" python3 "$work/scripts/guide_commands.py"
}

# What the root helper does for updates and cleanup. It really changes the container.
maintenance() {
  if command -v dnf; then
    dnf -y --setopt=install_weak_deps=False install "${fedora_maintenance_packages[@]}"
  fi
  TUXLY_DISTRO_TESTS=1 python3 -I "$work/brain/distro_tests/real_changes.py"
  # Not only the helper: Flatpak needs none, so Tuxly itself does this.
  HOME=/root TUXLY_DISTRO_TESTS=1 "$work/venv/bin/python" "$work/brain/distro_tests/real_flatpaks.py"
}

if [ ! -e /run/.containerenv ] && [ ! -e /.dockerenv ]; then
  echo "This installs packages, so it only runs in a container." >&2
  exit 2
fi
# Toolbx and Distrobox both create this file, and show the computer's own files in /run/host.
if [ -e /run/.toolboxenv ] || [ -e /run/host/etc ]; then
  echo "This container is kept, and shares your home folder. Use a new one, as shown above." >&2
  exit 2
fi
case ${1:-all} in
  setup | suite | commands | guide | maintenance) "$1" ;;
  all)
    setup
    status=0
    # shellcheck source=/dev/null
    if [ "$(. /etc/os-release && echo "$ID")" != debian ]; then
      suite || status=1
      commands || status=1
      guide || status=1
    fi
    maintenance || status=1
    exit "$status"
    ;;
  *)
    echo "Usage: $0 [setup|suite|commands|guide|maintenance]" >&2
    exit 2
    ;;
esac
