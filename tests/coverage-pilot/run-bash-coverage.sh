#!/usr/bin/env bash
# Measure lines executed in the wrapper without contacting npx or Playwright.
set -euo pipefail
unset BASH_ENV ENV
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
source_path=skills/playwright/scripts/playwright_cli.sh
git_cmd=(git -C "$root")
if command -v wslpath >/dev/null && command -v git.exe >/dev/null && [[ -f $root/.git ]] &&
    grep -Eq '^gitdir: [[:alpha:]]:' "$root/.git"; then
    git_cmd=(git.exe -C "$(wslpath -w "$root")")
fi
revision=$("${git_cmd[@]}" rev-parse HEAD | tr -d '\r')
output=$(cd "${1:?pass an existing empty report directory}" && pwd)
trace="$output/bash-lines.txt"
(set -o noclobber; : > "$trace")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
target="$work/playwright_cli.sh"
"${git_cmd[@]}" show "$revision:$source_path" > "$target"
mkdir -p "$work/with-npx" "$work/no-npx"
bash_bin=$(command -v bash)
timeout_bin=$(command -v timeout)
printf '#!%s\nprintf "%%s\\0" "$@" > "$NPX_LOG"\n' "$bash_bin" > "$work/with-npx/npx"
chmod +x "$work/with-npx/npx"
export NPX_LOG="$work/npx.log"

run() {
    local name=$1 expected_status=$2 mock_path=$3 session=$4
    shift 4
    local actual_status=0
    : > "$NPX_LOG"
    PATH="$mock_path" PLAYWRIGHT_CLI_SESSION="$session" TARGET="$target" TRACE="$trace" \
        "$timeout_bin" 10 "$bash_bin" -c '
            remaining=500
            set -T
            trap "if [[ \${BASH_SOURCE[0]} == \"\$TARGET\" ]]; then
                test \$((remaining--)) -gt 0 || exit 99
                printf \"%s\\n\" \"\$LINENO\" >> \"\$TRACE\"
            fi" DEBUG
            . "$TARGET"
        ' _ "$@" || actual_status=$?
    test "$actual_status" = "$expected_status"
    if [[ $expected_status = 0 ]]; then
        local expected=(--yes --package @playwright/cli playwright-cli)
        if [[ $name = env-session ]]; then
            expected+=(--session "$session")
        fi
        printf '%s\0' "${expected[@]}" "$@" > "$work/expected"
        cmp "$work/expected" "$NPX_LOG"
    else
        test ! -s "$NPX_LOG"
    fi
    printf 'PASS %s\n' "$name"
}
run missing-npx 1 "$work/no-npx" '' open
run plain 0 "$work/with-npx" '' open 'file with spaces'
run env-session 0 "$work/with-npx" S open
run explicit-session 0 "$work/with-npx" S --session A open
run explicit-equals 0 "$work/with-npx" S --session=A
run no-arguments 0 "$work/with-npx" ''
sort -nu -o "$trace" "$trace"
test -s "$trace"
printf '%s\n' "$revision" > "$output/bash-revision.txt"
printf 'Bash %s, executed source lines: %s\n' "$BASH_VERSION" "$(paste -sd, "$trace")"
