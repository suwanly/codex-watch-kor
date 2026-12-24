#!/bin/sh
# Finder runs .command files with "; exit". Keep the window useful on return.
project=$(dirname "$0")
if ! [ -t 0 ] || ! [ -t 1 ]; then
    cd "$project" || exit 1
    exec python3 -m codex_watch_kor --color --once
fi
while :; do
    (cd "$project" && exec python3 -m codex_watch_kor --color)
    status=$?
    if [ "$status" -eq 0 ]; then
        printf '\ncodex-watch-kor 모니터를 종료했습니다.\n'
    else
        printf '\ncodex-watch-kor 실행 오류 (종료 코드 %s). 위의 오류 내용을 확인해 주세요.\n' "$status"
    fi
    printf '[Enter] 다시 시작   [s + Enter] 터미널로 돌아가기   [q + Enter] 종료  '
    IFS= read -r answer || exit "$status"
    case "$answer" in
        q|Q) exit 0 ;;
        s|S) exec "${SHELL:-/bin/sh}" -i ;;
    esac
done
