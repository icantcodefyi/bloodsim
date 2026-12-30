#!/bin/sh
set -e
cd "$(dirname "$0")"
PATH="$HOME/.blood/bin:$PATH"
mkdir -p ../out
blood build vmm.main -o ../out/bloodsim.new
codesign -s - --entitlements entitlements.plist -f ../out/bloodsim.new 2>/dev/null
mv -f ../out/bloodsim.new ../out/bloodsim
