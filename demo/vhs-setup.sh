# Sourced (hidden) at the start of each tape: fake home from the demo data,
# `usagectl` on PATH, UTC, a short prompt. "Today" is pinned to the demo's
# last day (2026-12-04) by adding --until when a command has no window, so the
# GIFs show the same week as demo/golden/ and the README screenshots.
export TZ=UTC
END=2026-12-04
python3 /w/demo/make_demo.py --out /tmp/demo/home --end "$END" > /dev/null
export HOME=/tmp/demo/home
usagectl() {
  case " $* " in
    *" --until "*|*" --since "*|*" --after "*) PYTHONPATH=/w python3 -m usagectl "$@" ;;
    *) PYTHONPATH=/w python3 -m usagectl "$@" --until "$END" ;;
  esac
}
export PS1='\[\e[38;2;79;166;229m\]$\[\e[0m\] '
clear
