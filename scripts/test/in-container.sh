#!/usr/bin/env bash
# Runs INSIDE the test container that run-offline.sh starts: copies the sources, then runs every suite at the same time as
# an unprivileged user and prints one line for each. The exit status is 0 only when every suite passed.
#
# A new directory of tests must be added to a suite below; tests/security/test_offline_runner.py fails until it is.
set -euo pipefail

WORK=/work
RESULTS=/tmp/results
SUITES=(as-root backend kiosk installer model-runtime security boot-harness self-check design frontend)

# run_suite <name> <command>...: runs the command with its output in <name>.log and notes how it ended and how long it took.
run_suite() {
    local name=$1 started=$SECONDS outcome=PASS
    shift
    "$@" >"$RESULTS/$name.log" 2>&1 || outcome=FAIL
    echo "$outcome $((SECONDS - started))" >"$RESULTS/$name.outcome"
}

if [ "$(id -u)" -eq 0 ]; then
    # /proc/net/route has one header line and one line per route.
    if [ "$(wc -l </proc/net/route)" -gt 1 ]; then
        echo "ERROR: this container has a network, so passing here would not show that the tests work offline" >&2
        exit 1
    fi
    # A snapshot, so an edit made while the tests run cannot change their outcome, and nothing is written to the sources.
    mkdir -p "$WORK"
    tar -C /src --exclude=./.git --exclude=./.venv --exclude=./dist --exclude=./frontend/dist --exclude=node_modules \
        --exclude=__pycache__ -cf - . | tar -C "$WORK" -xf -
    ln -s /opt/frontend/node_modules "$WORK/frontend/node_modules"
    # The few tests that need root, for example to give a file another owner. All others must pass without it.
    cd "$WORK"
    mkdir -p "$RESULTS"
    run_suite as-root python3 -m pytest -q -p no:cacheprovider -m root kiosk/tests tests/security
    chown -R tester:tester "$WORK" "$RESULTS"
    exec runuser -u tester -- env HOME=/home/tester PYTHONDONTWRITEBYTECODE=1 PAI_TEST_COVERAGE="${PAI_TEST_COVERAGE:-0}" \
        bash "$WORK/scripts/test/in-container.sh"
fi

cd "$WORK"
coverage_options=()
if [ "${PAI_TEST_COVERAGE:-0}" = 1 ]; then
    coverage_options=(--cov=backend --cov=kiosk --cov=installer --cov=model_runtime --cov=helper_service --cov=scripts --cov=os --cov-branch --cov-report=)
fi

pytest_suite() {
    local name=$1
    shift
    COVERAGE_FILE="$RESULTS/.coverage.$name" run_suite "$name" \
        python3 -m pytest -q -p no:cacheprovider ${coverage_options[@]+"${coverage_options[@]}"} "$@"
}

frontend_checks() {
    cd "$WORK/frontend" && npm run typecheck && npm run lint && npm test && npm run build
}

pytest_suite backend backend/tests &
pytest_suite kiosk kiosk/tests &
pytest_suite installer installer/tests helper_service/tests &
pytest_suite model-runtime model_runtime/tests &
pytest_suite security tests/security tests/test_bash_support.py tests/test_documents.py tests/test_project_plan.py &
pytest_suite boot-harness tests/end_to_end --ignore=tests/end_to_end/test_selfcheck_script.py &
pytest_suite self-check tests/end_to_end/test_selfcheck_script.py &
pytest_suite design tests/design &
run_suite frontend frontend_checks &
wait

# What the test program itself says at the end, for example "506 passed in 39.94s".
summary_of() {
    grep -E '[0-9]+ (passed|failed|error)' "$RESULTS/$1.log" | tail -n 1 | sed -E 's/\x1b\[[0-9;]*m//g; s/^[= ]+//; s/[= ]+$//'
}

failed=()
printf '\n%-13s %-6s %8s  %s\n' SUITE RESULT SECONDS SUMMARY
for name in "${SUITES[@]}"; do
    read -r outcome seconds <"$RESULTS/$name.outcome" || outcome=FAIL
    [ "$outcome" = PASS ] || failed+=("$name")
    printf '%-13s %-6s %8s  %s\n' "$name" "$outcome" "${seconds:-?}" "$(summary_of "$name" || echo 'no summary: see its output below')"
done

echo
echo "Skipped, with the reason (a test that needs root is skipped in its own suite and run in as-root):"
grep -h '^SKIPPED' "$RESULTS"/*.log | sort | uniq || echo "nothing"

for name in ${failed[@]+"${failed[@]}"}; do
    echo
    echo "==== $name failed; the end of its output:"
    tail -n 60 "$RESULTS/$name.log"
done

if [ "${PAI_TEST_COVERAGE:-0}" = 1 ]; then
    echo
    echo "Lines and branches of the Python code that no test ran (files that are fully covered are left out):"
    python3 -m coverage combine --quiet --data-file="$RESULTS/coverage" "$RESULTS"/.coverage.*
    # --ignore-errors: some tests run copies of the code from a temporary directory that is gone by now.
    python3 -m coverage report --data-file="$RESULTS/coverage" --ignore-errors --show-missing --skip-covered \
        --omit='*/tests/*,/tmp/*'
fi

if [ "${#failed[@]}" -gt 0 ]; then
    echo
    echo "FAILED: ${failed[*]}"
    exit 1
fi
echo
echo "Every suite passed, with no network."
