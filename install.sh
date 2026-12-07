#!/usr/bin/env bash
# Install rsync-commander from this checkout on Linux:
#   - `rsync-commander` on your PATH (an editable uv tool install, so it tracks this checkout)
#   - an application-menu launcher with icon (~/.local/share/applications + hicolor icons)
#
#   ./install.sh               install / reinstall
#   ./install.sh --no-gui      CLI only (no Qt, no launcher); for headless boxes
#   ./install.sh --uninstall   remove all of the above
set -euo pipefail

NAME=rsync-commander
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"

gui=1
mode=install
for arg in "$@"; do
    case "$arg" in
        --no-gui) gui=0 ;;
        --uninstall) mode=uninstall ;;
        -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
    esac
done

case "$(uname -s)" in
    Linux) ;;
    Darwin) echo "On macOS use: uv run $NAME install-app" >&2; exit 1 ;;
    *) echo "unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }

if [ "$mode" = uninstall ]; then
    if command -v uv >/dev/null; then
        uv tool uninstall "$NAME" 2>/dev/null || true
    fi
    rm -f "$DATA/applications/$NAME.desktop"
    rm -f "$DATA"/icons/hicolor/*/apps/"$NAME".png
    command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" || true
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$DATA/icons/hicolor" 2>/dev/null || true
    say "uninstalled $NAME"
    exit 0
fi

# uv: needed for the install and by the launcher.
if ! command -v uv >/dev/null; then
    for d in "$HOME/.local/bin" "$HOME/.cargo/bin"; do
        [ -x "$d/uv" ] && PATH="$d:$PATH"
    done
fi
if ! command -v uv >/dev/null; then
    read -r -p "uv is not installed. Install it now from astral.sh? [Y/n] " ans
    case "${ans:-y}" in
        [Yy]*) curl -LsSf https://astral.sh/uv/install.sh | sh
               PATH="$HOME/.local/bin:$PATH" ;;
        *) echo "uv is required: https://docs.astral.sh/uv/" >&2; exit 1 ;;
    esac
fi

spec="$HERE"
[ "$gui" = 1 ] && spec="$HERE[gui]"
say "installing $NAME onto your PATH (uv tool install --editable)"
uv tool install --force --editable "$spec"

bindir="$(realpath -m "$(uv tool dir --bin)")"
case ":$PATH:" in
    *":$bindir:"*) ;;
    *) say "adding $bindir to PATH in your shell config"
       uv tool update-shell || true
       export PATH="$bindir:$PATH"
       path_note=1 ;;
esac

if [ "$gui" = 1 ]; then
    say "installing desktop launcher and icons"
    # The icon is rendered with Qt; offscreen works with no display (e.g. over ssh).
    QT_QPA_PLATFORM=offscreen "$bindir/$NAME" install-app
fi

say "done"
echo "  run:       $NAME            (GUI)    |  $NAME --help"
[ "$gui" = 1 ] && echo "  launcher:  '$NAME' in your application menu"
[ "${path_note:-0}" = 1 ] && echo "  open a new terminal (or: export PATH=\"$bindir:\$PATH\") to pick up the PATH change"
echo "  uninstall: $HERE/install.sh --uninstall"
