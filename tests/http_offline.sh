#!/usr/bin/env bash
set -euo pipefail
root=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONNOUSERSITE=1
unset PYTHONPATH
export NODE_PATH="$root/frontend/node_modules"
(cd frontend && node node_modules/typescript/bin/tsc --noEmit && node node_modules/vite/bin/vite.js build)
python -m pip wheel --no-index --no-deps --no-build-isolation -w "$work" .
cd "$work"
python -m venv clean
clean/bin/python -m pip install --no-index ./*.whl
clean/bin/cellar-serve --help
PATH="$PWD/clean/bin:$PATH" clean/bin/python "$root/tests/launcher.py"
clean/bin/python "$root/tests/loopback.py" -v
PATH="$PWD/clean/bin:$PATH" clean/bin/python "$root/tests/stdio_acceptance.py" -v
clean/bin/python -m pip install --no-index "$root"/dist/media/*.whl
clean/bin/python "$root/tests/catalog_check.py"
clean/bin/python "$root/tests/browser.py"
