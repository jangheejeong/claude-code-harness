#!/bin/bash
# PreToolUse hook (matcher: Bash): PR 본문을 쓰는 gh 명령은 pr-explain 스킬을 거친 뒤에만 허용한다.
# 대상: `gh pr create`/`gh pr new`, 본문을 바꾸는 `gh pr edit --body/--body-file/-b/-F`.
# 판정: 이 세션 대화 기록(transcript)에 pr-explain 스킬 호출이 있으면 통과.
# Deny protocol: reason on stderr + exit 2. Allow: exit 0, silent.
#
# 알려진 한계(의도적으로 막지 않음):
# - `gh api -X PATCH .../pulls/N -f body=...` 처럼 gh api 로 본문을 바꾸는 우회는 보지 않는다.
# - 서브에이전트에서 실행돼도 훅이 받는 transcript_path 는 메인 세션 기록이다.
#   그래서 메인에서 pr-explain 을 한 번 실행하면 서브에이전트의 PR 생성도 통과하고,
#   서브에이전트 안에서만 실행한 pr-explain 은 인정되지 않는다.
# - 대화 기록에 pr-explain 호출 흔적 문자열이 있기만 하면 통과한다(호출 대상 PR 은 구분하지 않는다).
# - 따옴표 안을 비우므로 `bash -c "gh pr create ..."` 는 보지 않는다. heredoc 본문의 홑따옴표 개수가
#   홀수면 뒤따르는 명령이 따옴표 구간으로 잘못 묶여 빠질 수 있다.
# - `gh pr -R o/r create` 처럼 하위 명령 앞에 옵션이 오거나, `-bx` 처럼 옵션과 값이 붙은 형태는 보지 않는다.
# - perl 이 없으면(macOS 는 /usr/bin/perl 기본 탑재) 문자열 정리 없이 ; & | 로만 나눈다.

set -u

INPUT=$(cat)

# --- JSON extraction: jq -> python3 -> loud-warn fail-open (block-destructive.sh 와 같은 방식) ---
read_field() {
  local field="$1"
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$INPUT" | jq -r --arg f "$field" '
      if $f == "command" then .tool_input.command // "" else .transcript_path // "" end' 2>/dev/null
  elif command -v python3 >/dev/null 2>&1; then
    printf '%s' "$INPUT" | python3 -c '
import json, sys
field = sys.argv[1]
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if field == "command":
    print(data.get("tool_input", {}).get("command", ""))
else:
    print(data.get("transcript_path", ""))
' "$field" 2>/dev/null
  else
    return 1
  fi
}

if ! command -v jq >/dev/null 2>&1 && ! command -v python3 >/dev/null 2>&1; then
  echo "[require-pr-explain] WARNING: jq and python3 both missing — pr-explain guard is DISABLED" >&2
  exit 0
fi
# 빠른 탈출: gh 뒤 공백/이스케이프나 JSON 유니코드 이스케이프가 없는 일반 명령에서는 파서를 띄우지 않는다.
case "$INPUT" in
  *\\u*|*\\U*|*gh[[:space:]\\]*) ;;
  *) exit 0 ;;
esac

CMD=$(read_field command) || CMD=""
[ -z "$CMD" ] && exit 0

# 판별 전에 명령 문자열을 한 번 정리한다.
# 1) 줄 끝 `\` 이어쓰기를 합친다. 2) 따옴표 안 문자열을 비운다(여러 줄 포함).
# 3) 줄바꿈·;·&·| 를 명령 구분으로 보고 한 줄에 한 조각씩 나눈다.
# 따옴표 안을 먼저 비우므로 커밋 메시지·제목 속 글자에는 반응하지 않는다.
command_segments() {
  if command -v perl >/dev/null 2>&1; then
    printf '%s' "$CMD" | perl -0777 -pe '
      s/\\\n/ /g;
      s/"(?:[^"\\]|\\.)*"/""/gs;
      s/\x27[^\x27]*\x27/\x27\x27/gs;
      s/[;&|]/\n/g;
    '
  else
    printf '%s' "$CMD" | tr ';&|' '\n\n\n'
  fi
}

# 조각 안의 gh 호출을 `gh pr <하위명령> ...` 꼴로 떼어 낸다.
# 앞에 rtk·command·환경변수·경로(/opt/homebrew/bin/gh)가 붙어도 잡는다.
GH_PR_PREFIX='(^|[[:space:](`])([^[:space:]()`]*/)?gh[[:space:]]+pr[[:space:]]+'

gh_pr_calls() {
  command_segments | grep -E "$GH_PR_PREFIX" | sed -E "s#.*${GH_PR_PREFIX}#gh pr #"
}

writes_pr_body() {
  local call sub
  while IFS= read -r call; do
    # 도움말 요청은 그 gh 호출 안에서만 본다(다른 명령의 -h 는 무시).
    printf '%s' "$call" | grep -Eq '[[:space:]](--help|-h)([[:space:]]|$)' && continue
    sub=$(printf '%s' "$call" | awk '{print $3}')
    case "$sub" in
      create|new) return 0 ;;
      edit)
        printf '%s' "$call" | grep -Eq '[[:space:]](--body|--body-file|-b|-F)([[:space:]=]|$)' && return 0
        ;;
    esac
  done <<EOF
$(gh_pr_calls)
EOF
  return 1
}

pr_explain_used() {
  local transcript
  transcript=$(read_field transcript) || transcript=""
  [ -n "$transcript" ] && [ -f "$transcript" ] || return 1
  grep -Eq '"skill"[[:space:]]*:[[:space:]]*"([A-Za-z0-9_-]+:)?pr-explain"|<command-name>/?([A-Za-z0-9_-]+:)?pr-explain</command-name>' "$transcript"
}

writes_pr_body || exit 0
pr_explain_used && exit 0

echo "BLOCKED (require-pr-explain.sh): PR 본문은 pr-explain(플러그인 설치 시 code-harness:pr-explain) 스킬로 작성해야 합니다. Skill 도구로 pr-explain 을 먼저 실행해 본문을 만든 뒤 다시 시도하세요." >&2
exit 2
