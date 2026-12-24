#!/bin/bash
# Double-click on macOS to boot WattXpense in presentation mode.
cd "$(dirname "$0")" || exit 1
exec python3 present.py
