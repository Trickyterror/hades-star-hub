#!/usr/bin/env bash
# Build the Lambda bundle (arm64, Python 3.13) without Docker: binary wheels only.
set -euo pipefail
cd "$(dirname "$0")/.."

OUT=build/lambda
rm -rf "$OUT"
mkdir -p "$OUT"

python3 -m pip install --quiet --no-compile --only-binary=:all: \
  --implementation cp --python-version 3.13 \
  --platform manylinux_2_34_aarch64 --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 \
  --target "$OUT" -r requirements-lambda.txt

cp -r src/hshub "$OUT/"
# Fonts for the scoreboard images, from Ubuntu's packages (fonts-dejavu-core, fonts-unifont):
# not kept in the repository. Unifont is GPL-2+ with the font embedding exception.
mkdir -p "$OUT/hshub/fonts"
for f in /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf \
         /usr/share/fonts/opentype/unifont/unifont.otf; do
  [ -f "$f" ] || { echo "missing font $f: apt-get install fonts-dejavu-core fonts-unifont" >&2; exit 1; }
  cp "$f" "$OUT/hshub/fonts/"
done
find "$OUT" -name '__pycache__' -prune -exec rm -rf {} +
echo "Lambda bundle ready in $OUT ($(du -sh "$OUT" | cut -f1))"
