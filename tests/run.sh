#!/usr/bin/env bash
# Run GTK tests offscreen. The test process never needs root or a live bus.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export GSETTINGS_BACKEND=memory GTK_A11Y=none GSK_RENDERER=cairo
command=(/usr/bin/python3 -B -m unittest discover -s tests "$@")

if command -v gtk4-broadwayd >/dev/null; then
    tmp=$(mktemp -d)
    display=":$((1000 + $$ % 10000))"
    gtk4-broadwayd --unixsocket="$tmp/display" "$display" &
    pid=$!
    cleanup_display() {
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        rm -f -- "$tmp/display"
        rmdir -- "$tmp"
    }
    trap cleanup_display EXIT
    for _ in {1..100}; do
        [[ -S $tmp/display ]] && break
        sleep 0.02
    done
    [[ -S $tmp/display ]] && kill -0 "$pid" || { echo "GTK display failed to start" >&2; exit 1; }
    GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" "${command[@]}"
elif command -v xvfb-run >/dev/null; then
    GDK_BACKEND=x11 xvfb-run -a "${command[@]}"
else
    "${command[@]}"
fi
