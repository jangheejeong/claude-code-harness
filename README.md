# Claude Code Harness

Claude Code의 기본 동작을 덮어쓰지 않고, 계획·구현·리뷰·릴리스를 일관되게 돕는 가벼운 개인용 하네스입니다.

## 구성

- 에이전트 6개: `explorer`, `planner`, `coder`, `tester`, `reviewer`, `documenter`
- 스킬 10개: `/plan`, `/work`, `/review`, `/release`, `/setup`, `/orchestrator`, `/pr-explain`, `/sequence-brief`, `/pr-wait`, `/frontend-design`
- 안전 훅 3개: 파괴적 명령 차단, 비밀 파일 쓰기 차단, pr-explain 없이 PR 본문 쓰기 차단
- 알림 훅 1개: `git push`·PR 생성 뒤와 세션 재개 때 `/pr-wait` 감시를 띄우라고 안내(아무것도 차단하지 않음)
- 설치기: 정본을 전역 Claude 설정에 심볼릭 링크하고, 확인된 과거 복제본만 백업 후 정리

수명주기 훅 루프, 디스크 재시도 카운터, 외부 phase runner, 에이전트 호출 알림, 편집 후 자동 lint는 사용하지 않습니다. 재시도가 필요하면 `/orchestrator`가 대화 안에서만 조율합니다.

## 권장 흐름

작은 수정은 메인 에이전트가 직접 처리합니다. 요구사항이나 위험이 있는 변경은 다음 흐름을 사용합니다.

```text
(흐름이 바뀌면 /sequence-brief) → /plan → /work → /review → /release
```

- `/plan`: `Plans.md`에 범위와 인수 기준을 정리합니다.
- `/work`: 승인된 Phase 하나를 작게 구현합니다. tester는 필요할 때만 사용합니다.
- `/review`: 스펙, 보안, 정확성·유지보수성, 성능·운영성의 네 관점을 한 번 검토합니다.
- `/release`: 사용자가 요청했을 때만 문서·커밋·푸시·PR을 준비합니다.
- `/orchestrator`: 비단순 작업의 전체 흐름과 수정·재리뷰를 조율합니다. 최초 리뷰를 포함해 최대 3회만 수행합니다.
- `/pr-explain`: 사람 리뷰어가 PR을 빨리 읽도록 읽기 전용 안내서를 만듭니다. 승인 판정은 `/review`가 맡습니다.
- `/sequence-brief`: 작업을 시작하기 전에 지금 흐름·고친 뒤 흐름·작업 계획을 시퀀스 그림 아티팩트로 만들고, 리뷰 에이전트 검토와 사용자 확인을 받은 뒤 작업합니다.
- `/pr-wait`: PR 을 만들거나 내가 만든 PR 에 push 하면 머지·닫힘까지 5분마다 GitHub 을 확인하는 백그라운드 스크립트를 띄웁니다. 조용할 때는 모델을 부르지 않아 토큰이 들지 않고, 새 리뷰·실패한 검사가 생기거나 지정한 리뷰어(`--approver`)가 모두 승인했을 때만 세션을 깨워 대응합니다. 전원 승인 뒤에도 머지·닫힘까지 감시를 이어 갑니다.
- `/frontend-design`: 새 화면이나 화면 개편에서 뻔한 기본값을 피하는 디자인 지침입니다(anthropics/skills, Apache-2.0).

같은 지적이 반복되거나, 결과가 불명확하거나, 세 번째 리뷰에서도 승인되지 않으면 자동 진행을 멈추고 사용자에게 보고합니다.

## 모델과 추론 강도

| 역할 | 모델 | 추론 강도 |
|---|---|---|
| 새 메인 세션 | Sonnet | high |
| planner, reviewer | Opus | high |
| coder, tester | Sonnet | high |
| explorer | Sonnet | medium |
| documenter | Sonnet | low |

판단 오류의 비용이 큰 역할에 Opus를 쓰고, 구현·검증에는 Sonnet을 사용합니다. 탐색과 문서화는 작업 성격에 맞춰 강도를 낮춰 토큰과 지연을 줄입니다.

## 설치

```bash
git clone https://github.com/jangheejeong/claude-code-harness.git
cd claude-code-harness
python3 scripts/install.py --workspace /path/to/your/workspace
```

설치기는 다음 원칙을 지킵니다.

- `~/.claude/agents`, `~/.claude/skills`, `~/.claude/hooks`에 이 저장소를 가리키는 링크를 만듭니다.
- 기존 사용자 설정과 관리 대상이 아닌 파일은 보존합니다.
- 해시가 일치하는 과거 하네스 복제본만 타임스탬프 백업으로 옮깁니다.
- 오래된 하네스 훅 등록, `HARNESS_RUN_PHASE`, 과거 하네스가 켠 실험적 Agent Teams 값을 제거합니다.
- workspace의 `settings.local.json`에서는 퇴역한 하네스 훅과 공유 설정에 이미 있는 완전 중복 훅만 제거합니다. 권한·MCP·사용자 훅은 보존합니다.
- 실행 중인 세션과 세션 기록은 종료하거나 삭제하지 않습니다. 설정 변경은 새 세션에 적용됩니다.

변경 내용을 먼저 확인하려면 `--dry-run`을 사용하세요.

```bash
python3 scripts/install.py --workspace /path/to/your/workspace --dry-run
```

레거시 정리가 필요 없는 새 환경에서는 네이티브 플러그인으로 설치할 수도 있습니다(훅 중복 실행 방지를 위해 `install.py`와 둘 중 하나만 사용하며, 플러그인 설치 시 스킬은 `/code-harness:plan`처럼 `/code-harness:<skill>` 네임스페이스로 호출합니다): `claude plugin marketplace add jangheejeong/claude-code-harness && claude plugin install code-harness@jangheejeong-harness`

## 검증

```bash
python3 -m unittest discover -s tests -v
bash .claude/hooks/tests/run-tests.sh
```

설치 후 새 Claude Code 세션에서 `/skills`로 스킬을 확인할 수 있습니다. 이미 존재하는 에이전트·스킬 디렉터리는 실행 중에도 다시 읽히지만, 설정 훅 변경은 새 세션에서 확인하는 편이 가장 확실합니다.

개인 사용자 설정은 새 세션의 메인을 Sonnet/high로 두는 구성을 권장합니다. 이미 재개한 세션은 저장된 모델을 유지합니다.

```json
{
  "model": "sonnet",
  "effortLevel": "high"
}
```

이 하네스와 역할이 겹치거나 매 응답 훅을 추가하는 `claude-mem`, `superpowers`, `harness`, `feature-dev`, `code-review` 플러그인은 삭제 대신 비활성화를 권장합니다. `security-guidance`가 여러 마켓플레이스에 있으면 공식판 하나만 활성화합니다.

운영 원칙과 문제 해결 방법은 [HARNESS.md](HARNESS.md)를 참고하세요.

## 설계 근거

- [Claude Code skills](https://code.claude.com/docs/en/skills): 스킬 본문은 호출 후 컨텍스트에 남으므로 짧게 유지합니다.
- [Claude Code subagents](https://code.claude.com/docs/en/sub-agents): 격리 가치가 있는 독립 작업에만 subagent를 사용합니다.
- [Claude Code hooks](https://code.claude.com/docs/en/hooks): 훅은 여러 설정 계층에서 합쳐지므로 최소 안전 가드와 짧은 알림만 둡니다.
- [Claude Code model configuration](https://code.claude.com/docs/en/model-config): 역할별 모델 alias와 추론 강도를 명시합니다.
