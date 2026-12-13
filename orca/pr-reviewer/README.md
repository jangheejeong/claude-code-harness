# Orca PR Reviewer 규칙 템플릿

Orca 봇 홈(`~/.orca/bots/<bot-name>/`)에 바로 적용할 수 있는 GitHub PR 리뷰 봇 규칙 세트입니다. Claude Code 하네스(`.claude/`)와 별도로 동작하며, `scripts/install.py`의 심볼릭 링크·훅 계약에는 영향을 주지 않습니다.

## 파일 구성

| 파일 | 역할 |
|---|---|
| [SOUL.md](SOUL.md) | Orca PR 리뷰 봇의 핵심 행동 규칙(호출 조건, Triage 동적 스케일링, 4관점 기준, SLAP 클린코드 기준, CodeRabbit 한국어 보고·Files changed 인라인 게시, 계정 격리 원칙) |
| [pr-review-criteria.md](pr-review-criteria.md) | `memory/pr-review-criteria.md`에 두는 상세 리뷰 체크리스트와 실전 클린코드 판단 예시 |

## 1. Orca 봇 홈에 적용하기

```bash
BOT_HOME="$HOME/.orca/bots/<bot-name>"
mkdir -p "$BOT_HOME/memory"

cp orca/pr-reviewer/SOUL.md "$BOT_HOME/SOUL.md"
cp orca/pr-reviewer/pr-review-criteria.md "$BOT_HOME/memory/pr-review-criteria.md"
```

복사한 파일에서 아래 플레이스홀더를 본인 환경에 맞게 치환합니다.

- `<owner-github-login>`: 기본 리뷰에 사용하는 GitHub 로그인(예: 회사 계정)
- `<personal-github-login>`: 별도로 격리할 개인 GitHub 로그인(단일 계정이면 해당 항목 삭제)
- `<bot-home>`: 봇 홈 경로(예: `~/.orca/bots/<bot-name>`)

## 2. `code-review-skill` 설치 (선택 로딩용)

언어·프레임워크·보안·성능 체크리스트를 선택 로딩하려면 봇 홈의 `skills/` 디렉터리에 [`awesome-skills/code-review-skill`](https://github.com/awesome-skills/code-review-skill)을 설치합니다. (Orca는 봇 홈의 `skills/`를 모든 에이전트에 연결합니다.)

```bash
mkdir -p "$BOT_HOME/skills"
git clone https://github.com/awesome-skills/code-review-skill.git \
  "$BOT_HOME/skills/code-review-skill"
```

`SOUL.md`의 충돌 규칙에 따라 스킬에서는 언어·보안·성능 체크 항목만 참고하고, 보고 형식·인라인 게시·`REQUEST_CHANGES` 최소화 원칙은 `SOUL.md`가 우선합니다.

## 3. 자동화(이벤트·Webhook) 연동

Orca CLI로 GitHub 이벤트 또는 로컬 전용 Webhook 자동화를 연결할 수 있습니다.

- **GitHub 이벤트 자동화**:
  - `github.pr_opened from=me`: 오너가 새 PR을 열 때 자동 리뷰
  - `github.review_requested`: 오너가 코드리뷰어로 지정될 때 자동 리뷰
- **로컬 전용 Webhook 자동화**:
  - 조직 GitHub App 권한을 넓히기 어렵거나 로컬 `gh pr create` / `git push` 직후 즉시 리뷰를 띄우고 싶을 때, Orca Webhook 자동화를 만들고 페이로드로 `{"pr_url": "..."}`를 전달합니다.
  - Webhook URL은 Orca UI의 자동화 카드에서 `Copy URL`로 복사해 로컬 래퍼나 감시 워처에 연결합니다.

```bash
orca automations trigger-options --bot <bot-name>
```

## 4. 회사·개인 GitHub 계정 분리 운영

한 머신에서 회사 계정(`<owner-github-login>`)과 개인 계정(`<personal-github-login>`)을 함께 쓸 때, 전역 `gh auth switch`를 호출하면 동시에 실행 중인 다른 에이전트나 터미널 세션의 인증이 섞일 수 있습니다.

- `gh auth login`으로 두 계정을 모두 등록해 둡니다.
- 기본 계정은 회사 계정으로 유지하고, 개인 저장소(`<personal-github-login>/*`)를 조회·리뷰·게시할 때만 명령 단위로 토큰을 주입합니다.

```bash
GH_TOKEN="$(gh auth token --user <personal-github-login>)" \
  gh pr view <PR_URL>
```
