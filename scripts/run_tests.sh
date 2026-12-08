#!/usr/bin/env bash
# The one command to run the whole suite, on both interpreters.
#
# The repository has no venv of its own: python3 is whatever the shell resolves,
# and a second interpreter is tried when one is on the PATH (or named in
# PYTHON_311). Every credential-shaped variable is cleared first, because no test
# may reach the network.
set -u
cd "$(dirname "$0")/.." || exit 2
for name in $(env | cut -d= -f1 | grep -E '^(GITHUB_TOKEN|GH_TOKEN|.*_API_KEY|.*_TOKEN)$'); do
    unset "$name"
done
status=0
for interpreter in python3 "${PYTHON_311:-python3.11}"; do
    command -v "$interpreter" >/dev/null 2>&1 || continue
    echo "--- $("$interpreter" -V 2>&1)"
    "$interpreter" -m unittest discover -s tests || status=1
done
exit "$status"
