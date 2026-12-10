#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
app=dist/GeminiCodex.app
arch=$(uname -m)
image="dist/GeminiCodex-macOS-${arch}.dmg"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
codesign --verify --deep --strict "$app"
ditto "$app" "$stage/GeminiCodex.app"
ln -s /Applications "$stage/Applications"
hdiutil create -ov -volname "Gemini + Codex" -format UDZO -srcfolder "$stage" "$image"
hdiutil verify "$image"
