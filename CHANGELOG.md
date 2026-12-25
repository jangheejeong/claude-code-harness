# Changelog

## 2026-12-24

- `pr-wait`가 `--approver`로 지정한 리뷰어 전원이 현재 head를 승인하면 `approved`를 보고하고(지금 실패 중인 검사 포함), 내가 만든 PR에 push한 뒤에도 머지·닫힘까지 감시를 이어 갑니다.
- `pr-wait`가 `review` check-run이 도는 동안에는 보고를 미뤘다가 모아서 전달합니다(머지·닫힘은 바로 보고). 리뷰 본문 지적 대응과 `claude` 봇 스레드 처리, 라운드당 push 한 번 규칙을 더했습니다.
- `git push`·PR 생성 뒤와 세션 재개 때 `/pr-wait` 감시를 안내하는 `remind-pr-wait.sh` 훅을 추가하고, 설치기와 플러그인(v2.3.0)에 등록했습니다.
- `pr-explain` 본문 맨 위에 유즈케이스 절을 두고, Walkthrough를 원인 → 변경으로 나눴습니다. 시퀀스 다이어그램 분량·분리·표기 규칙과 본문 문장 규칙도 보강했습니다.

## 2026-12-20

- 저장소 로컬 `.claude/settings.json`과 계약 테스트를 3개 안전 훅(`block-destructive`, `protect-secrets`, `require-pr-explain`) 기준으로 일치시키고, Bash 훅에 JSON 유니코드 이스케이프(`\uXXXX`) 우회를 방어한 빠른 탈출(fast-path)을 추가했습니다.
- `scripts/install.py`가 하위 디렉터리·참조 파일을 가진 다중 파일 스킬(`pr-wait`, `pr-explain`, `sequence-brief`, `frontend-design`) 복제본과 `__pycache__` 바이트코드를 안전하게 식별·백업하되 불완전 부분 복사본은 거부하도록 보강했습니다.
- 6개 서브에이전트에 `disallowedTools`(중첩 `Agent` 호출 차단 및 읽기 전용 에이전트의 `Edit`/`Write` 차단)와 `explorer`의 `omitClaudeMd: true`를 적용하고, `pr-wait` 스크립트 경로를 `${CLAUDE_SKILL_DIR}` 기반으로 전환했습니다.
- 네이티브 플러그인 설치를 지원하는 `.claude-plugin/plugin.json` 및 `.claude-plugin/marketplace.json`(v2.2.0)을 추가했습니다.

## 2026-11-23

- Antigravity용 하네스(agy-code-harness)에서 `pr-explain`, `frontend-design` 스킬을 가져왔습니다. PR 안내서는 대화에 Markdown으로 돌려주고, GitHub 댓글은 초안만 만듭니다.
- coder와 reviewer에 단일 추상화 수준·내려가기 규칙 지침을 추가했습니다.

## 2026-09-19

- 역할별 모델과 추론 강도를 Opus·Sonnet·Haiku 특성에 맞게 조정했습니다.
- 에이전트와 스킬 프롬프트를 줄이고 tester와 documenter를 선택 사항으로 바꿨습니다.
- reviewer의 네 관점과 orchestrator의 최대 3회 수정·재리뷰 계약을 명확히 했습니다.
- Stop 훅 루프, 외부 phase runner, 재시도 상태 파일, 에이전트 알림, 자동 lint 훅을 제거했습니다.
- 파괴적 명령과 비밀 파일 쓰기를 막는 두 안전 훅만 유지했습니다.
- 확인된 과거 복제본만 백업·정리하는 보수적 설치기와 회귀 테스트를 추가했습니다.
