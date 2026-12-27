#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The quick check: everything that runs in a couple of minutes, all at once.
#
#   unit     the offline tests in tests/ (pytest)
#   c6x      every DSP recording in CDJ_TEST_C6REC replayed for its first
#            C6REC_CYCLES core cycles by a c6xreplay built from this tree; the
#            verdict must be EXACT (recorded state hashes and bus writes match)
#   players  the release check's start, load and playhead checks on every
#            player set up here, CDJ_TEST_JOBS side by side (release_check.sh;
#            a player without firmware or a build is skipped)
#
# A part with nothing to run (no recordings, no player) is skipped.
#
#   usage: scripts/dev/test/quick.sh [unit|c6x|players ...]      (default: unit c6x)
#
#   CDJ_TEST_OUT      logs (default $TMPDIR/cdj-quick)
#   CDJ_TEST_PYTHON   a Python with pytest and pytest-xdist (default: the first that has them)
#   UNIT_SHARDS       pytest workers side by side (default 4)
#   CDJ_TEST_C6REC    .c6rec files, space separated
#   C6REC_CYCLES      default 200000000
#   CDJ_TEST_JOBS     players side by side (default 2)
#   CDJ_TEST_CHECKS   release checks to run (default start,load,playhead)
#
# On Windows run it from MSYS2's MINGW64 shell, which has the compiler and
# the DLLs the QEMU builds need.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EMU="$(cd "$HERE/../../.." && pwd)"
OUT="${CDJ_TEST_OUT:-${TMPDIR:-/tmp}/cdj-quick}"
mkdir -p "$OUT"
PARTS="${*:-unit c6x}"

pick_python() {
    for py in "${CDJ_TEST_PYTHON:-}" python3 python py; do
        [ -n "$py" ] && "$py" -c 'import pytest, xdist' > /dev/null 2>&1 && { echo "$py"; return; }
    done
}

run_unit() {
    local py rc=0
    py="$(pick_python)"
    [ -n "$py" ] || { echo "SKIP no Python with pytest and pytest-xdist (pip install -r requirements-dev.txt)"; return; }
    (cd "$EMU" && "$py" -m pytest tests -n "${UNIT_SHARDS:-4}" -q -p no:cacheprovider) > "$OUT/unit.log" 2>&1 || rc=1
    local passed failed
    passed=$(grep -aoE '[0-9]+ passed' "$OUT/unit.log" | awk '{s += $1} END {print s + 0}')
    failed=$(grep -aoE '[0-9]+ (failed|error)' "$OUT/unit.log" | awk '{s += $1} END {print s + 0}')
    if [ $rc = 0 ]; then echo "PASS $passed tests"; else echo "FAIL $failed of $((passed + failed)) tests (unit.log)"; fi
}

run_c6x() {
    local recs="" r
    for r in ${CDJ_TEST_C6REC:-}; do [ -f "$r" ] && recs="$recs $r"; done
    [ -n "$recs" ] || { echo "SKIP no recordings in CDJ_TEST_C6REC"; return; }
    make -s -C "$EMU/hw/dj/c6x" O="$OUT/c6x" "$OUT/c6x/c6xreplay" > "$OUT/c6x-build.log" 2>&1 \
        || { echo "FAIL c6xreplay did not build (c6x-build.log)"; return; }
    for r in $recs; do
        "$OUT/c6x/c6xreplay" "$r" "${C6REC_CYCLES:-200000000}" > "$OUT/c6x-$(basename "$r" .c6rec).log" 2>&1 &
    done
    wait
    local bad=""
    for r in $recs; do
        grep -aq '^verdict: EXACT' "$OUT/c6x-$(basename "$r" .c6rec).log" || bad="$bad $(basename "$r")"
    done
    if [ -z "$bad" ]; then echo "PASS $(echo $recs | wc -w | tr -d ' ') recordings EXACT"; else echo "FAIL not EXACT:$bad"; fi
}

run_players() {
    bash "$HERE/release_check.sh" --only "${CDJ_TEST_ONLY:-}" --checks "${CDJ_TEST_CHECKS:-start,load,playhead}" \
        --jobs "${CDJ_TEST_JOBS:-2}" --out "$OUT/players" > "$OUT/players.log" 2>&1
    local rc=$?
    if [ $rc = 0 ]; then echo "PASS release check (players.log)"; else echo "FAIL release check (players.log, $OUT/players/result.txt)"; fi
}

start=$(date +%s)
for p in $PARTS; do
    case "$p" in
        unit | c6x | players) "run_$p" > "$OUT/$p.result" 2>&1 & ;;
        *) echo "unknown part '$p' (unit, c6x, players)" >&2; exit 2 ;;
    esac
done
wait

fail=0
for p in $PARTS; do
    r="$(cat "$OUT/$p.result")"
    printf '%-6s %s\n' "$p" "$r"
    case "$r" in FAIL*) fail=1 ;; esac
    case "$p" in players) [ -f "$OUT/players/result.txt" ] && sed 's/^/         /' "$OUT/players/result.txt" ;; esac
done
echo "quick check: $(( $(date +%s) - start )) s, logs in $OUT"
exit $fail
