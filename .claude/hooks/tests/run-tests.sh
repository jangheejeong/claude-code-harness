#!/bin/bash
set -u

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
BLOCK="$ROOT/.claude/hooks/block-destructive.sh"
SECRETS="$ROOT/.claude/hooks/protect-secrets.sh"
PR_EXPLAIN="$ROOT/.claude/hooks/require-pr-explain.sh"
passed=0
failed=0

check() {
  local name="$1" expected="$2" script="$3" payload="$4" actual
  set +e
  printf '%s' "$payload" | bash "$script" >/dev/null 2>/dev/null
  actual=$?
  set -e
  if [ "$actual" -eq "$expected" ]; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
    printf 'FAIL %s: expected %s, got %s\n' "$name" "$expected" "$actual" >&2
  fi
}

set -e

check "root rm" 2 "$BLOCK" '{"tool_input":{"command":"rm -rf /"}}'
check "home rm" 2 "$BLOCK" '{"tool_input":{"command":"rm -rf $HOME"}}'
check "system rm in compound command" 2 "$BLOCK" '{"tool_input":{"command":"echo ok && rm -rf /etc/cache"}}'
check "force push" 2 "$BLOCK" '{"tool_input":{"command":"git push --force origin main"}}'
check "short force push" 2 "$BLOCK" '{"tool_input":{"command":"git -C repo push -f origin main"}}'
check "force refspec" 2 "$BLOCK" '{"tool_input":{"command":"git push origin +main"}}'
check "remote hard reset" 2 "$BLOCK" '{"tool_input":{"command":"git reset --hard origin/main"}}'
check "physical disk write" 2 "$BLOCK" '{"tool_input":{"command":"dd if=/tmp/x of=/dev/rdisk2"}}'
check "build cleanup" 0 "$BLOCK" '{"tool_input":{"command":"rm -rf build"}}'
check "normal push" 0 "$BLOCK" '{"tool_input":{"command":"git push origin feature/x"}}'
check "local hard reset" 0 "$BLOCK" '{"tool_input":{"command":"git reset --hard HEAD~1"}}'
check "invalid input fails open" 0 "$BLOCK" 'not-json'

check "env file" 2 "$SECRETS" '{"tool_input":{"file_path":"/tmp/.env.local"}}'
check "private key" 2 "$SECRETS" '{"tool_input":{"file_path":"/tmp/client.pem"}}'
check "credential json" 2 "$SECRETS" '{"tool_input":{"file_path":"/tmp/aws-credentials.json"}}'
check "mcp config" 2 "$SECRETS" '{"tool_input":{"file_path":"/tmp/.mcp.json"}}'
check "env template" 0 "$SECRETS" '{"tool_input":{"file_path":"/tmp/.env.example"}}'
check "credential docs" 0 "$SECRETS" '{"tool_input":{"file_path":"/tmp/credentials.md"}}'
check "source token name" 0 "$SECRETS" '{"tool_input":{"file_path":"/tmp/token_service.py"}}'
check "ordinary source" 0 "$SECRETS" '{"tool_input":{"file_path":"/tmp/service.py"}}'

TMP=$(mktemp -d)
trap 'rm -r "$TMP"' EXIT
printf '%s\n' '{"type":"user","message":"hi"}' > "$TMP/without.jsonl"
printf '%s\n' '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Skill","input":{"skill":"pr-explain"}}]}}' > "$TMP/with.jsonl"
pr_payload() {  # $1 command, $2 transcript
  printf '{"tool_input":{"command":%s},"transcript_path":"%s"}' "$(printf '%s' "$1" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')" "$2"
}

check "pr create without pr-explain" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr create --title x --body-file b.md' "$TMP/without.jsonl")"
check "pr new alias without pr-explain" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr new --title x --body-file b.md' "$TMP/without.jsonl")"
check "pr edit body-file without pr-explain" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr edit 12 --body-file b.md' "$TMP/without.jsonl")"
check "pr edit after push" 2 "$PR_EXPLAIN" "$(pr_payload 'git push origin x && gh pr edit 3 -F b.md' "$TMP/without.jsonl")"
check "pr create with pr-explain" 0 "$PR_EXPLAIN" "$(pr_payload 'gh pr create --title x --body-file b.md' "$TMP/with.jsonl")"
check "pr create help" 0 "$PR_EXPLAIN" "$(pr_payload 'gh pr create --help' "$TMP/without.jsonl")"
check "pr edit title only" 0 "$PR_EXPLAIN" "$(pr_payload 'gh pr edit 12 --title "use -b flag"' "$TMP/without.jsonl")"
check "commit message mentions pr create" 0 "$PR_EXPLAIN" "$(pr_payload 'git commit -m "docs: gh pr create usage"' "$TMP/without.jsonl")"
check "pr view" 0 "$PR_EXPLAIN" "$(pr_payload 'gh pr view 12 --json body' "$TMP/without.jsonl")"
check "rtk prefix" 2 "$PR_EXPLAIN" "$(pr_payload 'rtk gh pr create --fill' "$TMP/without.jsonl")"
check "absolute gh path" 2 "$PR_EXPLAIN" "$(pr_payload '/opt/homebrew/bin/gh pr create --fill' "$TMP/without.jsonl")"
check "command builtin prefix" 2 "$PR_EXPLAIN" "$(pr_payload 'command gh pr create --fill' "$TMP/without.jsonl")"
check "env var prefix" 2 "$PR_EXPLAIN" "$(pr_payload 'GH_REPO=o/r gh pr create --fill' "$TMP/without.jsonl")"
check "line continuation body" 2 "$PR_EXPLAIN" "$(pr_payload $'gh pr edit 12 --title x \\\n  --body-file b.md' "$TMP/without.jsonl")"
check "heredoc body mentions -h" 2 "$PR_EXPLAIN" "$(pr_payload $'gh pr create --body-file - <<EOF\nCLI 에 -h 옵션 추가\nEOF' "$TMP/without.jsonl")"
check "quoted title mentions -h" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr create --title "fix -h flag" --body-file b.md' "$TMP/without.jsonl")"
check "help on another command" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr create --body-file b.md && ls -h' "$TMP/without.jsonl")"
check "semicolon inside quoted title" 2 "$PR_EXPLAIN" "$(pr_payload 'gh pr edit 12 --title "a;b" --body-file f' "$TMP/without.jsonl")"
check "ordinary command fast-path" 0 "$PR_EXPLAIN" "$(pr_payload 'python3 -m unittest discover -s tests' "$TMP/without.jsonl")"
check "block-destructive ordinary command fast-path" 0 "$BLOCK" '{"tool_input":{"command":"python3 -m unittest discover -s tests"}}'
check "unicode escaped rm blocked" 2 "$BLOCK" '{"tool_input":{"command":"\u0072\u006d -rf /"}}'
check "unicode escaped git force push blocked" 2 "$BLOCK" '{"tool_input":{"command":"\u0067\u0069\u0074 push --force origin main"}}'
check "unicode escaped gh pr create blocked" 2 "$PR_EXPLAIN" '{"tool_input":{"command":"\u0067\u0068 pr create --title x --body y"},"transcript_path":"'"$TMP/without.jsonl"'"}'
check "pr-explain invalid input fails open" 0 "$PR_EXPLAIN" 'not-json'

printf '%s passed, %s failed\n' "$passed" "$failed"
[ "$failed" -eq 0 ]
