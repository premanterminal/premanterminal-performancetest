#!/usr/bin/env bash
# Linux / macOS: makes `premanterminal-performancetest` available from anywhere.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${HOME}/.local/bin"
SCRIPT="${DIR}/premanterminal-performancetest.py"

command -v python3 >/dev/null 2>&1 || { echo "python3 not found. Install Python 3.8+ first." >&2; exit 1; }
chmod +x "${SCRIPT}"
mkdir -p "${BIN}"
ln -sf "${SCRIPT}" "${BIN}/premanterminal-performancetest"
echo "Linked: ${BIN}/premanterminal-performancetest -> ${SCRIPT}"

case ":${PATH}:" in
  *":${BIN}:"*) echo "OK: ${BIN} is already in PATH." ;;
  *)
    RC="${HOME}/.bashrc"; [ -n "${ZSH_VERSION:-}" ] || [ "$(basename "${SHELL:-}")" = "zsh" ] && RC="${HOME}/.zshrc"
    echo "export PATH=\"\$HOME/.local/bin:\$PATH\"" >> "${RC}"
    echo "Added ~/.local/bin to PATH in ${RC}. Run:  source ${RC}" ;;
esac
command -v k6 >/dev/null 2>&1 && echo "k6 found: $(k6 version | head -1)" || echo "NOTE: k6 is not installed yet. See README (Installation)."
echo "Test it:  premanterminal-performancetest --help"
