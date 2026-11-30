#!/usr/bin/env bash
# kairo-wrapper.sh — symlinked to ~/.local/bin/kairo.
# Activates the managed venv and execs the real kairo CLI.

KAIRO_HOME="${KAIRO_HOME:-$HOME/.kairo}"
VENV="$KAIRO_HOME/.venv"

if [[ ! -d "$VENV" ]]; then
    echo "kairo: venv not found at $VENV" >&2
    echo "Re-run the installer: curl -fsSL https://murali2212.github.io/kairo-ai/install.sh | bash" >&2
    exit 1
fi

exec "$VENV/bin/kairo" "$@"
