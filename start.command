#!/bin/bash
# Mac: double-click this file.
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then
  echo "Python is not installed. Opening the download page..."; open https://www.python.org/downloads/
  echo "Install Python, then double-click this file again."; read -p "Press Enter to close"; exit 1
fi
if [ ! -d .venv ]; then echo "First-time setup (1-2 minutes)..."; python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; fi
.venv/bin/python app.py
