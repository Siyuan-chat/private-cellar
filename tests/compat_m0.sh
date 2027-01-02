#!/usr/bin/env bash
# Run from a clean checkout with locked build tools installed. No network needed.
set -euo pipefail
base=8113b3eeeb157cf831d54448cb38793719de80a3
root=$PWD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/base" "$work/build" "$work/home"
git archive "$base" cellar | tar -x -C "$work/base"
cp -R cellar pyproject.toml LICENSE "$work/build/"
cp tests/compat_m0.py "$work/"
export HOME="$work/home" PYTHONNOUSERSITE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
unset PYTHONPATH
cd "$work"
python -m pip wheel --no-index --no-build-isolation --no-deps -w wheels ./build
python -m venv clean
clean/bin/python -m pip install --no-index wheels/*.whl
PYTHONPATH="$work/base" clean/bin/python -S compat_m0.py seed
clean/bin/python -I compat_m0.py check
PYTHONPATH="$work/base" clean/bin/python -S compat_m0.py reverse
mkdir migration
cp compat_m0.py migration/
(
 cd migration
 PYTHONPATH="$work/base" ../clean/bin/python -S compat_m0.py seed
 ../clean/bin/python -I compat_m0.py upgrade
 PYTHONPATH="$work/base" ../clean/bin/python -S compat_m0.py reject
 mv fixture.sqlite3 preserved-v2
 mkdir -p "$HOME/.private-cellar"
 ../clean/bin/cellar-schema restore original
 ../clean/bin/cellar-schema verify
 ../clean/bin/cellar-schema upgrade
 ../clean/bin/cellar-schema backup verified-v2
 mv "$HOME/.private-cellar/cellar.sqlite3" upgraded
 ../clean/bin/cellar-schema restore original
 mv "$HOME/.private-cellar/cellar.sqlite3" fixture.sqlite3
 PYTHONPATH="$work/base" ../clean/bin/python -S compat_m0.py restored
)
PATH="$work/clean/bin:$PATH" clean/bin/python "$root/tests/installed_cli.py"
mkdir old2
git -C "$root" archive 575a41892a9615b6aca730ac56e36dc204728df5 cellar | tar -x -C old2
cp "$root/tests/compat_v2.py" .
for step in seed upgrade reject restore verify; do
 case "$step" in
 upgrade|restore) clean/bin/python -I compat_v2.py "$step";;
 *) PYTHONPATH="$work/old2" clean/bin/python -S compat_v2.py "$step";;
 esac
done
