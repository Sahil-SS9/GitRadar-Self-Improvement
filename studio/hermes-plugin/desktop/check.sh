#!/bin/sh
# Prove the desktop half against a Hermes Desktop source checkout, without touching that checkout:
# its apps/ are copied to a scratch folder (node_modules linked, not copied), this plugin and its test are
# put beside the desktop's own plugin tests, and the desktop's own test runner loads the plugin through
# the real runtime loader.
#   studio/hermes-plugin/desktop/check.sh /path/to/hermes-agent        (needs its apps/desktop node_modules installed)
set -eu
SRC=${1:?usage: check.sh /path/to/hermes-agent-checkout}
HERE=$(cd "$(dirname "$0")" && pwd)
[ -d "$SRC/apps/desktop/node_modules" ] || { echo "check.sh: $SRC/apps/desktop has no node_modules; install it first" >&2; exit 2; }
WORK=$(mktemp -d "${TMPDIR:-/tmp}/gitradar-desktop-check.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
( cd "$SRC" && tar --exclude=apps/desktop/node_modules --exclude=apps/desktop/release --exclude=apps/desktop/dist \
    --exclude=apps/desktop/build -cf - apps/desktop apps/shared package.json pnpm-workspace.yaml ) | tar -xf - -C "$WORK"
mkdir "$WORK/apps/desktop/node_modules"
for entry in "$SRC"/apps/desktop/node_modules/* "$SRC"/apps/desktop/node_modules/.[a-z]*; do
  [ -e "$entry" ] || continue
  name=$(basename "$entry")
  [ "$name" = "@hermes" ] && continue
  ln -s "$entry" "$WORK/apps/desktop/node_modules/$name"
done
mkdir "$WORK/apps/desktop/node_modules/@hermes"
ln -s ../../../shared "$WORK/apps/desktop/node_modules/@hermes/shared"
[ -d "$SRC/node_modules" ] && ln -s "$SRC/node_modules" "$WORK/node_modules"
mkdir -p "$WORK/apps/desktop/src/contrib/__fixtures__/gitradar-studio"
cp "$HERE/plugin.js" "$WORK/apps/desktop/src/contrib/__fixtures__/gitradar-studio/plugin.js"
cp "$HERE/tests/gitradar-studio.integration.test.tsx" "$WORK/apps/desktop/src/contrib/"
cd "$WORK/apps/desktop" && npx vitest run --project ui src/contrib/gitradar-studio.integration.test.tsx
