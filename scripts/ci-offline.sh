#!/usr/bin/env bash
# Checks that Tuxly answers with no network at all. The workflow runs it in a network namespace
# that has only the loopback interface, so there is nothing that could be reached by mistake.
#
#   scripts/ci-offline.sh <path of ollama> <model that is already downloaded>
set -euo pipefail

ollama="${1:?path of ollama}"
export TUXLY_OFFLINE_MODEL="${2:?name of the model}"
XDG_DATA_HOME="$(mktemp -d)"
export XDG_DATA_HOME
work="$(mktemp -d)"

step() { printf '\n=== %s\n' "$*"; }
fail() { echo "FAILED: $*" >&2; exit 1; }

step "The only network interface is loopback"
ip -brief address
[ "$(ip -brief link | wc -l)" -eq 1 ] || fail "there is another network interface"
for address in https://1.1.1.1 https://ollama.com https://api.anthropic.com; do
  if curl --silent --max-time 5 --output /dev/null "$address"; then fail "$address answered"; fi
  echo "$address can't be reached"
done

step "Before Ollama is started, the message says how to start it"
PATH="$(dirname "$ollama"):$PATH" tuxly ask --offline "hello" 2>&1 | tee "$work/off" || true
grep -q "ollama serve" "$work/off" || fail "wrong message"

"$ollama" serve > "$work/ollama.log" 2>&1 &
trap 'kill %1' EXIT
timeout 30 sh -c 'until curl -sf http://127.0.0.1:11434/api/version; do sleep 1; done'

step "A model that isn't downloaded"
TUXLY_OFFLINE_MODEL=granite4.1:30b tuxly ask --offline "hello" 2>&1 | tee "$work/missing" || true
grep -q "ollama pull granite4.1:30b" "$work/missing" || fail "wrong message"

step "A question that needs a tool"
time tuxly ask --offline "How full is my system disk, in percent?" 2> >(tee "$work/progress") \
  | tee "$work/answer"
grep -q "→ checking disk usage" "$work/progress" || fail "no tool was used"
used="$(df --output=pcent / | tail -n 1 | tr -dc '0-9')"
echo "(df says ${used}%)"
grep -qE "\b${used} ?%" "$work/answer" || fail "the answer doesn't have the number from the tool"

step "A chat with a follow-up question"
printf 'Which kernel is this computer running?\nAnd how much memory does it have?\n' \
  | tuxly chat --offline 2>&1 | tee "$work/chat"
grep -qF "$(uname -r | cut -d- -f1)" "$work/chat" || fail "the kernel is missing"

step "Ctrl+C stops the model too"
timeout --signal=INT 20 tuxly ask --offline \
  "Explain in great detail how Linux boots, step by step." || true
cpu() { ps -C llama-server -o cputimes= | awk '{ sum += $1 } END { print sum + 0 }'; }
# It finishes the few hundred words it is reading at that moment. The answer itself would take
# minutes, so becoming idle soon means that it was stopped.
for waited in $(seq 5 5 60); do
  before="$(cpu)"
  sleep 5
  if [ "$(($(cpu) - before))" -le 1 ]; then break; fi
done
echo "the model was idle after at most $waited seconds"
[ "$waited" -lt 60 ] || fail "the model is still working"

step "Everything worked without a network"
