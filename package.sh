#!/bin/sh
# Build a zip that Krita can import through
# Tools > Scripts > Import Python Plugin from File.
set -eu

cd "$(dirname "$0")"

out=dist/krita_mpv_docker.zip

mkdir -p dist
rm -f "$out"
zip -r "$out" krita_mpv_docker.desktop krita_mpv_docker \
    -x '*/__pycache__/*' '*.pyc'

echo "Built $out"
