#!/bin/bash
# Installs the packaged app on a clean Fedora or Ubuntu without Python, and uses its real window.
#
# Only for a container that is thrown away afterwards, and that was started with --init. CI runs it
# with the folder that has the packages, and with one for pictures of the windows.
set -Eeuo pipefail

here=$(cd "$(dirname "$0")" && pwd)
user=tuxly-tests
python=/usr/lib/Tuxly/brain/bin/python3.12

install_app() {
  local packages=$1
  # setpriv belongs to the app's own needs, so it isn't installed here.
  if command -v dnf > /dev/null; then
    dnf --assumeyes --quiet --setopt=install_weak_deps=False install "$packages"/*.rpm \
      /usr/bin/Xvfb openbox xdotool ImageMagick procps-ng polkit
  else
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      "$packages"/*.deb xvfb openbox xdotool imagemagick procps pkexec > /dev/null
  fi
  # On Fedora, WebKit brings one along through GStreamer. Tuxly must not need it.
  rm --force /usr/bin/python3*
}

fail() {
  echo "FAILED: $*"
  import -window root "$pictures/failed.png" || true
  ps -u "$user" -o pid,ppid,args
  tail -n 30 "$HOME"/*.log
  exit 1
}

wait_until() {
  for _ in {1..40}; do
    if "$@"; then return; fi
    sleep 0.5
  done
  fail "$*"
}

# Opens a window like the app menu does, without the PATH of a terminal. Its number is in $window,
# and its process in $app.
open_window() {
  env "$@" tuxly 2>> "$HOME/window.log" &
  app=$!
  window=$(timeout 30 xdotool search --sync --all --onlyvisible --pid "$app" --name Tuxly | tail -n 1)
  # Long enough that the thread that asked for the brain has ended. The brain has to outlive it.
  sleep 15
}

ask() {
  xdotool windowactivate --sync "$1" type --delay 40 "$2"
  xdotool key Return
}

close_window() { xdotool windowactivate --sync "$1" key alt+F4; }
saved() { grep --quiet --text --fixed-strings -- "$1" "$HOME/.local/share/tuxly/chats.db"; }
brains() { [[ $(pgrep --count --full 'tuxly_brain serve') == "$1" ]]; }
nothing_left() { ! pgrep --full 'tuxly_brain|bin/claude|^tuxly|WebKit' > /dev/null; }
picture() { import -window root "$pictures/$1.png"; }

use_app() {
  trap 'fail "line $LINENO"' ERR
  Xvfb :7 -screen 0 1280x900x24 2> "$HOME/display.log" &
  display=$!
  export DISPLAY=:7
  mkdir -p "$HOME/.local/bin"
  sleep 2
  # Decides which window gets the keyboard, as on every desktop.
  openbox 2> "$HOME/windows.log" &
  sleep 2

  echo "== The offline model is not running, and its program is only in /usr/local/bin"
  open_window TUXLY_OFFLINE=1
  ask "$window" "anyone there"
  wait_until saved "Ollama is installed but not running"
  picture no-model
  kill "$app"
  wait_until nothing_left

  "$python" -I "$here/app_test_model.py" &

  echo "== One question, with a check that runs the system's own programs"
  open_window TUXLY_OFFLINE=1
  first=$window first_app=$app
  ask "$first" check
  wait_until saved "Scripted answer after a check"
  saved '"is_error": false'
  picture answer

  echo "== The token and the library path"
  brain=$(pgrep --full 'tuxly_brain serve')
  tr '\0' '\n' < "/proc/$brain/environ" > "$HOME/environment"
  if grep -E '^(LD_|PYTHON)' "$HOME/environment"; then fail "changed environment"; fi
  for process in $(pgrep --euid "$user"); do
    # secrets.token_urlsafe(32) has 43 characters.
    if cat "/proc/$process/cmdline" "/proc/$process/environ" 2> /dev/null \
      | grep --text -E '[A-Za-z0-9_-]{43}'; then fail "a token that others can see"; fi
  done
  "$python" -I -c '
from tuxly_brain.tools.runner import run_command
print(run_command(["pkexec", "--version"]).stdout)' | grep "pkexec version"

  echo "== Two windows, each with its own brain"
  open_window TUXLY_OFFLINE=1
  brains 2
  ask "$window" "second window"
  wait_until saved "Scripted answer to second window"
  ask "$first" "first window"
  wait_until saved "Scripted answer to first window"

  echo "== Closing one leaves the other"
  close_window "$first"
  wait_until brains 1
  wait "$first_app" || fail "the window that was closed ended with $?"
  ask "$window" "still here"
  wait_until saved "Scripted answer to still here"
  close_window "$window"
  wait_until nothing_left

  # ABRT is how Rust and GTK crash. Rust ignores the first SEGV that another process sends.
  for signal in ABRT KILL; do
    echo "== The window ends with $signal in the middle of an answer"
    open_window TUXLY_OFFLINE=1
    ask "$window" wait
    sleep 2
    picture "during-$signal"
    kill -s "$signal" "$app"
    wait_until nothing_left
  done

  echo "== Without Claude Code"
  open_window TUXLY_OFFLINE=0
  ask "$window" "anyone online"
  wait_until saved "needs Claude Code"
  picture no-claude
  kill "$app"
  wait_until nothing_left

  echo "== Claude Code in ~/.local/bin is found, and ends with the window"
  cat > "$HOME/.local/bin/claude" <<'END'
#!/bin/bash
if [[ $1 == -v ]]; then echo "2.1.400 (Claude Code)"; exit; fi
touch ~/claude-started
cat > /dev/null
END
  chmod +x "$HOME/.local/bin/claude"
  open_window TUXLY_OFFLINE=0
  ask "$window" "anyone online"
  wait_until test -e "$HOME/claude-started"
  kill -s KILL "$app"
  wait_until nothing_left

  echo "== A brain that doesn't start"
  printf '#!/bin/bash\necho "ImportError: made up" >&2\nexit 1\n' > "$HOME/broken"
  chmod +x "$HOME/broken"
  open_window TUXLY_BRAIN="$HOME/broken"
  picture broken-brain
  kill "$app"
  wait_until nothing_left

  echo "== The end of the session takes the display away"
  open_window TUXLY_OFFLINE=1
  kill "$display"
  wait_until nothing_left
  echo "Everything worked."
}

if [[ $1 == --use ]]; then
  pictures=$2
  use_app
else
  install_app "$1"
  useradd --create-home "$user"
  # Only its name matters: Tuxly says whether Ollama is installed, and never starts it.
  install -D --mode 755 /bin/true /usr/local/bin/ollama
  mkdir -p "$2"
  chown "$user" "$2"
  exec runuser -u "$user" -- env -i HOME="/home/$user" PATH=/usr/bin:/bin LANG=C.UTF-8 \
    "$here/app-test.sh" --use "$(realpath "$2")"
fi
