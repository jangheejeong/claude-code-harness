#!/bin/bash
# PostToolUse(Bash)·SessionStart(resume) hook: pr-wait 감시를 띄우라는 짧은 안내를 컨텍스트에 넣는다.
# 감시를 훅이 직접 띄우지 않는다. 훅이 띄운 프로세스는 끝나도 세션을 깨우지 못한다.
# GitHub 를 부르지 않으며, 어떤 입력·오류에도 작업을 막지 않고 exit 0 으로 끝난다.
#
# 알려진 한계:
# - `bash -c "git push"` 처럼 따옴표 안에서 실행하는 push, git alias, `timeout 60 git push` 는 보지 않는다.
# - 백틱 치환이나 중첩된 `$(...)` 를 인자로 쓴 push, `gh pr -R o/r create` 는 보지 않는다.
# - 서브에이전트가 push 해도 안내가 들어간다.

command -v python3 >/dev/null 2>&1 || exit 0

# 스크립트는 heredoc(stdin)으로 읽으므로 훅 입력은 fd 3 으로 넘긴다.
# -I 가 없으면 작업 폴더의 json.py 같은 파일이 표준 모듈 대신 실행된다.
python3 -I - 3<&0 <<'PY'
import bisect
import json
import os
import re

PUSH_REMINDER = (
    "[pr-wait] 방금 git push 또는 PR 생성 명령을 실행했습니다. 사용자가 만든 열린 PR 의 것이면 "
    "pr-wait 스킬로 감시를 시작하거나 다시 띄우세요. 전원 승인 뒤 --approver 없이 감시하던 PR 에 "
    "push 했으면 그 감시를 멈추고 --approver 를 붙여 다시 띄우세요. 그 밖에 이미 감시 중이거나 "
    "열린 PR 이 없으면 아무것도 하지 마세요."
)
RESUME_REMINDER = (
    "[pr-wait] 이전 pr-wait 감시는 세션과 함께 끝났습니다. 이 세션이 감시하던 PR 이 아직 "
    "열려 있으면 pr-wait 스킬로 다시 띄우세요. 승인이 아직 덜 모였으면 --approver 를 붙이고, "
    "전원 승인이 끝났으면 --approver 없이 띄워 머지·닫힘까지 감시합니다."
)

HEREDOC_OPENER = re.compile(r"(?<!<)<<-?[ \t]*\\?([\"']?)([A-Za-z_][\w.-]*)(?![\w.-])\1")
QUOTED_ESCAPED_OR_COMMENT = re.compile(
    r"""\\\n|\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<!\S)#[^\n]*""", re.S
)
# The lookbehind keeps a long digit run from being rescanned at every position.
REDIRECT = re.compile(r"(?:(?<!\d)\d+|&)?(?:>>?|<{1,3})[&|]?[ \t]*[^\s;&|()<>]*")
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)")
COMMAND_SEPARATOR = re.compile(r"[;&|()`\n]")
PREFIX_WORDS = {"rtk", "proxy", "command", "env", "sudo", "time", "nohup",
                "if", "then", "else", "elif", "while", "do", "!", "{"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
GH_OPTIONS_WITH_VALUE = {"-R", "--repo"}
ENV_OPTIONS_WITH_VALUE = {"-u", "-C"}
NOTHING_DONE_OPTIONS = {"--dry-run", "--help", "-h"}


def neutralize(match):
    """Keep a simple quoted word; hide anything that could look like a command."""
    text = match.group()
    if text == "\\\n":
        return " "
    if text.startswith("#"):
        return ""
    if text[0] in "\"'" and re.fullmatch(r"[^\s;&|()<>`]+", text[1:-1]):
        return text[1:-1]
    return "_"


def drop_leading_options(words, options_with_value):
    while words and words[0].startswith("-"):
        words = words[2 if words[0] in options_with_value else 1:]
    return words


def drop_prefixes(words):
    """Drop what may precede the program name: assignments, wrappers and `env` options."""
    while words and (words[0] in PREFIX_WORDS or re.match(r"\w+=", words[0])):
        wrapper, words = words[0], words[1:]
        if wrapper == "env":
            words = drop_leading_options(words, ENV_OPTIONS_WITH_VALUE)
    return words


def line_numbers_by_text(lines):
    numbers = {}
    for number, line in enumerate(lines):
        numbers.setdefault(line.strip(" \t"), []).append(number)
    return numbers


def find_heredoc(line, body_start, numbers_by_text):
    """Return the first terminated opener on `line` and its terminator's line number."""
    for opener in HEREDOC_OPENER.finditer(line):
        terminators = numbers_by_text.get(opener.group(2), [])
        index = bisect.bisect_left(terminators, body_start)
        if index < len(terminators):
            return opener, terminators[index]
    return None, None


def drop_heredoc_bodies(command):
    """Remove heredoc bodies and terminators, keeping the rest of each opening line.

    It walks lines because one regex rescans the whole command for every unterminated `<<`.
    """
    lines = command.split("\n")
    numbers_by_text = line_numbers_by_text(lines)
    kept = []
    line_number = 0
    while line_number < len(lines):
        line = lines[line_number]
        opener, terminator = find_heredoc(line, line_number + 1, numbers_by_text)
        if opener:
            line = line[:opener.start()] + line[opener.end():]
            line_number = terminator
        kept.append(line)
        line_number += 1
    return "\n".join(kept)


def simple_commands(command):
    """Split a shell command line into the word lists of the commands it runs."""
    text = drop_heredoc_bodies(command)
    text = QUOTED_ESCAPED_OR_COMMENT.sub(neutralize, text)
    text = REDIRECT.sub(" ", text)
    # `$(...)` is one argument of the outer command and also a command of its own.
    text = "\n".join([SUBSTITUTION.sub("_", text), *SUBSTITUTION.findall(text)])
    for segment in COMMAND_SEPARATOR.split(text):
        words = drop_prefixes(segment.split())
        if words:
            yield words


def updates_remote_branch(push_args):
    if NOTHING_DONE_OPTIONS.intersection(push_args) or "--delete" in push_args:
        return False
    # -n is --dry-run and -d is --delete, also inside a cluster such as -nv.
    if any(re.fullmatch(r"-[A-Za-z]*[nd][A-Za-z]*", arg) for arg in push_args):
        return False
    refspecs = [arg for arg in push_args if not arg.startswith("-")][1:]
    return not (refspecs and all(re.match(r":.", spec) for spec in refspecs))


def is_git_push(args):
    args = drop_leading_options(args, GIT_OPTIONS_WITH_VALUE)
    return args[:1] == ["push"] and updates_remote_branch(args[1:])


def is_pr_create(args):
    args = drop_leading_options(args, GH_OPTIONS_WITH_VALUE)
    return args[:2] in (["pr", "create"], ["pr", "new"]) and not NOTHING_DONE_OPTIONS.intersection(args)


def publishes_to_pr(command):
    detectors = {"git": is_git_push, "gh": is_pr_create}
    for words in simple_commands(command):
        detector = detectors.get(os.path.basename(words[0]))
        if detector and detector(words[1:]):
            return True
    return False


def reminder_for(hook_input):
    event = hook_input.get("hook_event_name")
    if event == "SessionStart" and hook_input.get("source") == "resume":
        return RESUME_REMINDER
    if event == "PostToolUse" and publishes_to_pr(hook_input["tool_input"]["command"]):
        return PUSH_REMINDER
    return None


def main():
    with os.fdopen(3, "rb") as stream:
        hook_input = json.load(stream)
    reminder = reminder_for(hook_input)
    if reminder:
        output = {"hookEventName": hook_input["hook_event_name"], "additionalContext": reminder}
        print(json.dumps({"hookSpecificOutput": output}))


main()
PY
exit 0
