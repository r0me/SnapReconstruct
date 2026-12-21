#!/bin/sh
# macOS launcher: double-click to run snapreconstruct from this folder in Terminal.
cd "$(dirname "$0")" || exit 1
exec ./snapreconstruct "$@"
