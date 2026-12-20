#!/usr/bin/env bash
# Checks and sets up the environment for md_note_saver.py, md2book.py and md2book_ui.py (macOS / Linux).
# Creates .venv next to this script and installs requirements.txt into it.
# Usage: ./setup.sh            check and install anything missing
#        ./setup.sh --check    only check, install nothing
set -u

CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$SCRIPT_DIR/.venv"
REQS="$SCRIPT_DIR/requirements.txt"
OS="$(uname -s)"

ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✘\033[0m %s\n' "$*"; }
info() { printf '\n\033[1m%s\033[0m\n' "$*"; }

run_install() {  # print and run an install command, unless --check
  if [ "$CHECK_ONLY" -eq 1 ]; then
    warn "Would run: $*"
    return 0  # real state is re-checked afterwards
  fi
  echo "  → $*"
  "$@"
}

SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then SUDO="sudo"; fi

has_python()  { command -v python3 >/dev/null 2>&1; }
has_tkinter() { python3 -c 'import tkinter; tkinter.Tcl()' >/dev/null 2>&1; }
py_version()  { python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")'; }

# ---------------------------------------------------------------- installers
install_python() {
  case "$OS" in
    Darwin)
      if command -v brew >/dev/null 2>&1; then
        run_install brew install python python-tk
      else
        fail "Homebrew not found. Install Python from https://www.python.org/downloads/macos/"
        fail "(the python.org installer includes Tkinter), or install Homebrew from https://brew.sh"
        return 1
      fi ;;
    Linux) install_linux_pkgs python ;;
  esac
}

install_tkinter() {
  case "$OS" in
    Darwin)
      local py; py="$(command -v python3)"
      if command -v brew >/dev/null 2>&1 && \
         [[ "$(python3 -c 'import sys,os;print(os.path.realpath(sys.executable))')" == "$(brew --prefix)"* ]]; then
        run_install brew install "python-tk@$(py_version)"
      else
        fail "Your python3 ($py) has no Tkinter and isn't from Homebrew."
        fail "Install Python from https://www.python.org/downloads/macos/ (includes Tkinter)."
        return 1
      fi ;;
    Linux) install_linux_pkgs tk ;;
  esac
}

install_linux_pkgs() {  # $1 = python | tk
  local want="$1"
  if command -v apt-get >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python3 python3-tk" || pkgs="python3-tk"
    run_install $SUDO apt-get update && run_install $SUDO apt-get install -y $pkgs
  elif command -v dnf >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python3 python3-tkinter" || pkgs="python3-tkinter"
    run_install $SUDO dnf install -y $pkgs
  elif command -v yum >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python3 python3-tkinter" || pkgs="python3-tkinter"
    run_install $SUDO yum install -y $pkgs
  elif command -v pacman >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python tk" || pkgs="tk"
    run_install $SUDO pacman -S --needed --noconfirm $pkgs
  elif command -v zypper >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python3 python3-tk" || pkgs="python3-tk"
    run_install $SUDO zypper install -y $pkgs
  elif command -v apk >/dev/null 2>&1; then
    [ "$want" = python ] && pkgs="python3 py3-tkinter" || pkgs="py3-tkinter"
    run_install $SUDO apk add $pkgs
  else
    fail "No supported package manager found (apt, dnf, yum, pacman, zypper, apk)."
    fail "Install Python 3 and its Tkinter package manually."
    return 1
  fi
}

# ---------------------------------------------------------------- checks
echo "Setting up environment in $SCRIPT_DIR ($OS)"
case "$OS" in Darwin|Linux) ;; *) fail "Unsupported OS: $OS"; exit 1 ;; esac
PROBLEMS=0

info "1. Python 3"
if ! has_python; then
  warn "python3 not found"
  install_python
fi
if has_python; then
  ok "python3 $(py_version) at $(command -v python3)"
  if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 6))'; then
    fail "Python 3.6 or newer is required"; PROBLEMS=1
  fi
else
  fail "python3 is still not available"; PROBLEMS=1
fi

info "2. Tkinter"
if has_python; then
  if ! has_tkinter; then
    warn "Tkinter not available"
    install_tkinter
  fi
  if has_tkinter; then
    ok "Tkinter $(python3 -c 'import tkinter; print(tkinter.TkVersion)')"
  else
    fail "Tkinter is still not available"; PROBLEMS=1
  fi
else
  warn "Skipped (no python3)"
fi

info "3. Virtual environment (.venv) + packages"
venv_ok() { [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import sys' >/dev/null 2>&1; }
pkgs_ok() { "$VENV/bin/python" -c 'import markdown, pymupdf' >/dev/null 2>&1; }
if ! has_python; then
  warn "Skipped (no python3)"
else
  if ! venv_ok; then
    warn ".venv not found"
    if [ "$CHECK_ONLY" -eq 1 ]; then
      warn "Would run: python3 -m venv .venv"
    elif ! python3 -m venv "$VENV" >/dev/null 2>&1; then
      # Debian/Ubuntu ship venv separately
      rm -rf "$VENV"
      if [ "$OS" = Linux ] && command -v apt-get >/dev/null 2>&1; then
        run_install $SUDO apt-get install -y "python$(py_version)-venv" || run_install $SUDO apt-get install -y python3-venv
      fi
      python3 -m venv "$VENV" || true
    fi
  fi
  if venv_ok; then
    ok ".venv at $VENV"
    if ! pkgs_ok; then
      warn "Packages missing (markdown, pymupdf)"
      run_install "$VENV/bin/python" -m pip install --upgrade pip -q && \
        run_install "$VENV/bin/python" -m pip install -r "$REQS"
    fi
    if [ "$CHECK_ONLY" -eq 0 ] && ! "$VENV/bin/python" -c 'import tkinter' >/dev/null 2>&1; then
      warn "Tkinter not visible inside .venv (fine for md2book.py)"
    fi
    if pkgs_ok; then
      ok "markdown $("$VENV/bin/python" -c 'import markdown;print(markdown.__version__)'), pymupdf $("$VENV/bin/python" -c 'import pymupdf;print(pymupdf.VersionBind)')"
    else
      fail "Packages are still missing"; PROBLEMS=1
    fi
  else
    [ "$CHECK_ONLY" -eq 1 ] && PROBLEMS=1 || { fail "Could not create .venv"; PROBLEMS=1; }
  fi
fi

info "4. Display"
if [ "$OS" = Linux ] && [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  warn "No graphical display detected (DISPLAY/WAYLAND_DISPLAY unset)."
  warn "The app needs a desktop session (or X forwarding over SSH: ssh -X)."
else
  ok "Graphical display available"
fi

info "5. Scripts"
for f in md_note_saver.py md2book.py md2book_ui.py requirements.txt; do
  if [ -f "$SCRIPT_DIR/$f" ]; then ok "$f"; else fail "$f not found next to setup.sh"; PROBLEMS=1; fi
done
chmod +x "$SCRIPT_DIR"/*.py 2>/dev/null

echo
if [ "$PROBLEMS" -eq 0 ]; then
  printf '\033[32mAll set.\033[0m Run with:\n'
  echo "  .venv/bin/python md_note_saver.py     # note editor"
  echo "  .venv/bin/python md2book.py           # build EPUB + PDF from raw/"
  echo "  .venv/bin/python md2book_ui.py        # same, with a window"
else
  printf '\033[31mSetup incomplete\033[0m — see the messages above.\n'
  [ "$CHECK_ONLY" -eq 1 ] && echo "Run ./setup.sh without --check to install missing parts."
  exit 1
fi
