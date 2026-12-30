#!/bin/sh
# Builds the demo to ../out/gfx-demo. Run it with the SDK's emulator directory as its argument.
set -e
cd "$(dirname "$0")"
PATH="$HOME/.blood/bin:$PATH"
mkdir -p ../out
blood build gfx.main -o ../out/gfx-demo
