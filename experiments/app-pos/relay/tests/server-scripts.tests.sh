#!/usr/bin/env bash
# 렌탈 서버 스크립트 시험 (Linux, bash). MediaMTX·ffmpeg·Tailscale 없이 돈다.
#   bash relay/tests/server-scripts.tests.sh
set -u
here="$(cd "$(dirname "$0")" && pwd)"
relay="$(cd "$here/.." && pwd)"
deploy="$(cd "$relay/../deploy" && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

pass=0; fail=0
ok()   { pass=$((pass + 1)); echo "  ok   $1"; }
bad()  { fail=$((fail + 1)); echo "  FAIL $1"; [ -n "${2:-}" ] && echo "       $2"; }
expect_exit() {  # 설명, 기대 종료 코드, 명령...
  local what=$1 want=$2; shift 2
  out="$("$@" 2>&1)"; code=$?
  [ "$code" = "$want" ] && ok "$what" || bad "$what" "종료 코드 $code (기대 $want): $out"
}
contains()     { case "$out" in *"$2"*) ok "$1" ;; *) bad "$1" "'$2' 가 없음: $out" ;; esac; }
not_contains() { case "$out" in *"$2"*) bad "$1" "'$2' 가 출력에 있음" ;; *) ok "$1" ;; esac; }

printf '#!/bin/sh\nexit 0\n' > "$tmp/mediamtx"; chmod +x "$tmp/mediamtx"
printf '#!/bin/sh\nexit 0\n' > "$tmp/python"; chmod +x "$tmp/python"
: > "$tmp/a.mp4"; : > "$tmp/b.mp4"
good() {
  cat > "$tmp/.env" <<EOF
HAWKEYE_PUBLISH_USER=pubuser
HAWKEYE_PUBLISH_PASS=PubSecret123
HAWKEYE_READ_USER=readuser
HAWKEYE_READ_PASS=ReadSecret456
HAWKEYE_API_KEY=KeySecret789
HAWKEYE_BIND_IP=100.64.0.1
HAWKEYE_MEDIAMTX=$tmp/mediamtx
HAWKEYE_PYTHON=$tmp/python
HAWKEYE_RECORDINGS=$tmp/rec
HAWKEYE_DATA=$tmp/data
EOF
}
export HAWKEYE_ENV="$tmp/.env"

echo "== run-server.sh --check"
rm -f "$tmp/.env"
expect_exit "env 파일이 없으면 거부" 2 "$relay/run-server.sh" --check
good; sed -i 's/^HAWKEYE_PUBLISH_PASS=.*/HAWKEYE_PUBLISH_PASS=/' "$tmp/.env"
expect_exit "송출 비밀번호가 비면 거부" 2 "$relay/run-server.sh" --check
contains "  거부 이유에 변수 이름" "HAWKEYE_PUBLISH_PASS"
good; sed -i 's/^HAWKEYE_READ_USER=.*/HAWKEYE_READ_USER=pubuser/' "$tmp/.env"
expect_exit "송출·보기 계정이 같으면 거부" 2 "$relay/run-server.sh" --check
good; sed -i 's/^HAWKEYE_BIND_IP=.*/HAWKEYE_BIND_IP=0.0.0.0/' "$tmp/.env"
expect_exit "0.0.0.0 에 열기 거부" 2 "$relay/run-server.sh" --check
good; sed -i "s#^HAWKEYE_MEDIAMTX=.*#HAWKEYE_MEDIAMTX=$tmp/none#" "$tmp/.env"
expect_exit "실행 파일이 없으면 거부" 2 "$relay/run-server.sh" --check
good
expect_exit "올바른 설정은 통과" 0 "$relay/run-server.sh" --check
contains "  RTSP 주소는 Tailscale IP" "rtsp://100.64.0.1:8554"
contains "  SRT 주소는 Tailscale IP" "srt://100.64.0.1:8890"
not_contains "  송출 비밀번호를 출력하지 않음" "PubSecret123"
not_contains "  보기 비밀번호를 출력하지 않음" "ReadSecret456"

echo "== relay/mediamtx.server.yml (같은 카메라 겹침)"
# 경로 블록(다음 경로 전까지)에 그 줄이 있는가
path_has() { awk -v p="  $1:" -v want="$2" '$0==p{on=1;next} on&&/^  [^ #]/{on=0} on&&index($0,want){found=1} END{exit !found}' "$relay/mediamtx.server.yml"; }
for cam in cam1 cam2; do
  path_has "$cam" "overridePublisher: no" && ok "$cam 은 먼저 송출한 쪽을 지킴" || bad "$cam 은 먼저 송출한 쪽을 지킴" "overridePublisher: no 가 없음"
  path_has "$cam" "record: true" && ok "$cam 녹화" || bad "$cam 녹화" "record: true 가 없음"
done
for cam in cam1_ai cam2_ai; do
  path_has "$cam" "overridePublisher" && bad "$cam 은 밀어내기 허용 (파이프라인 재시작)" "overridePublisher 가 있음" || ok "$cam 은 밀어내기 허용 (파이프라인 재시작)"
done

echo "== deploy/run-alert.sh --check"
good; sed -i 's/^HAWKEYE_API_KEY=.*/HAWKEYE_API_KEY=/' "$tmp/.env"
expect_exit "API 키가 비면 거부" 2 "$deploy/run-alert.sh" --check
good; sed -i 's/^HAWKEYE_BIND_IP=.*/HAWKEYE_BIND_IP=0.0.0.0/' "$tmp/.env"
expect_exit "0.0.0.0 에 열기 거부" 2 "$deploy/run-alert.sh" --check
good
expect_exit "올바른 설정은 통과" 0 "$deploy/run-alert.sh" --check
contains "  앱 서버 주소" "http://100.64.0.1:8000"
contains "  라이브 주소는 계정을 가림" "rtsp://<보기 계정>@100.64.0.1:8554/cam1"
contains "  AI 화면 주소" "cam1_ai"
not_contains "  보기 비밀번호를 출력하지 않음" "ReadSecret456"
not_contains "  API 키를 출력하지 않음" "KeySecret789"
contains "  촬영 송출 주소 (계정을 가림)" "cam1=srt://100.64.0.1:8890?streamid=<송출 계정 가림>"
contains "  촬영 송출 주소 cam2" "cam2=srt://100.64.0.1:8890"
not_contains "  송출 비밀번호를 출력하지 않음" "PubSecret123"
not_contains "  송출 계정 이름을 출력하지 않음" "pubuser"
# 경보 서버에 실제로 넘기는 값 (가짜 python 이 받아 적는다)
printf '#!/bin/sh\nprintf "%%s" "$HAWKEYE_PUBLISH_STREAMS" > "%s/publish.txt"\n' "$tmp" > "$tmp/python"
expect_exit "실행하면 송출 주소를 경보 서버에 넘김" 0 "$deploy/run-alert.sh"
want="cam1=srt://100.64.0.1:8890?streamid=publish:cam1:pubuser:PubSecret123,cam2=srt://100.64.0.1:8890?streamid=publish:cam2:pubuser:PubSecret123"
[ "$(cat "$tmp/publish.txt" 2>/dev/null)" = "$want" ] && ok "  넘긴 값이 Larix 주소와 같은 꼴" || bad "  넘긴 값이 Larix 주소와 같은 꼴" "다른 값"
not_contains "  실행 출력에도 송출 비밀번호 없음" "PubSecret123"
printf '#!/bin/sh\nexit 0\n' > "$tmp/python"
good; echo "HAWKEYE_PUBLISH_STREAMS=cam3=srt://100.64.0.9:9000?streamid=publish:cam3:other:OtherSecret" >> "$tmp/.env"
expect_exit "직접 준 송출 주소를 그대로 씀" 0 "$deploy/run-alert.sh" --check
contains "  직접 준 주소" "cam3=srt://100.64.0.9:9000"
not_contains "  직접 준 주소의 비밀번호도 가림" "OtherSecret"
not_contains "  직접 준 주소의 계정도 가림" "other"
good; sed -i 's/^HAWKEYE_PUBLISH_USER=.*/HAWKEYE_PUBLISH_USER=/' "$tmp/.env"
expect_exit "송출 계정이 없어도 경보 서버는 뜸" 0 "$deploy/run-alert.sh" --check
contains "  촬영 탭을 못 쓴다고 알림" "촬영 송출 : 없음"

echo "== relay/replay-server.sh --dry-run"
good
export HAWKEYE_REPLAY_ENCODER=libx264
expect_exit "파일이 없으면 거부" 2 "$relay/replay-server.sh" "$tmp/none.mp4" --dry-run
expect_exit "시차가 숫자가 아니면 거부" 2 "$relay/replay-server.sh" "$tmp/a.mp4" "$tmp/b.mp4" --offset-ms abc --dry-run
expect_exit "모르는 인코더 거부" 2 env HAWKEYE_REPLAY_ENCODER=vp9 "$relay/replay-server.sh" "$tmp/a.mp4" --dry-run
expect_exit "영상 1개" 0 "$relay/replay-server.sh" "$tmp/a.mp4" --dry-run
contains "  cam1 로 보냄" "8554/cam1"
not_contains "  cam2 는 없음" "8554/cam2"
expect_exit "영상 2개, cam2 를 1.5초 건너뜀" 0 "$relay/replay-server.sh" "$tmp/a.mp4" "$tmp/b.mp4" --offset-ms 1500 --dry-run
contains "  cam2 앞 -ss 1.500" "-ss 1.500 -i $tmp/b.mp4"
contains "  cam1 은 0" "-ss 0.000 -i $tmp/a.mp4"
expect_exit "음수 시차는 cam1 을 건너뜀" 0 "$relay/replay-server.sh" "$tmp/a.mp4" "$tmp/b.mp4" --offset-ms -800 --dry-run
contains "  cam1 앞 -ss 0.800" "-ss 0.800 -i $tmp/a.mp4"
contains "  안드로이드 호환 형식" "format=yuv420p"
contains "  Main 프로파일" "-profile:v main"
contains "  B-프레임 없음" "-bf 0"
not_contains "  송출 비밀번호를 출력하지 않음" "PubSecret123"
not_contains "  앞뒤 멈춤을 안 쓰면 필터 없음" "tpad"
expect_exit "첫 장면 25초 · 마지막 장면 8초 멈춤" 0 "$relay/replay-server.sh" "$tmp/a.mp4" "$tmp/b.mp4" --lead-sec 25 --tail-sec 8 --dry-run
contains "  첫 장면 25초 · 마지막 장면 8초" "tpad=start_mode=clone:start_duration=25:stop_mode=clone:stop_duration=8"
case "$out" in *stop_duration=8*realtime*scale=*) ok "  복제한 장면도 실제 시간으로 (tpad 뒤 realtime)" ;; *) bad "  복제한 장면도 실제 시간으로 (tpad 뒤 realtime)" "$out" ;; esac
expect_exit "멈춤 시간이 숫자가 아니면 거부" 2 "$relay/replay-server.sh" "$tmp/a.mp4" --lead-sec abc --dry-run
expect_exit "음수 멈춤 거부" 2 "$relay/replay-server.sh" "$tmp/a.mp4" --tail-sec -3 --dry-run

echo "== deploy/cleanup.sh"
good
export HAWKEYE_TMUX_SESSION="hawkeye-test-$$"   # 실제 세션과 겹치지 않게
mkdir -p "$tmp/rec/cam1" "$tmp/data/snapshots" "$tmp/outside"
: > "$tmp/rec/cam1/a.mp4"; : > "$tmp/data/hawkeye.db"; : > "$tmp/outside/other.db"; : > "$tmp/outside/other.db-wal"
echo "HAWKEYE_DB=$tmp/outside/other.db" >> "$tmp/.env"
out="$(echo 아니 | "$deploy/cleanup.sh" 2>&1)"; code=$?
[ "$code" = 1 ] && [ -e "$tmp/rec/cam1/a.mp4" ] && ok "'삭제' 가 아니면 아무것도 안 지움" || bad "'삭제' 가 아니면 아무것도 안 지움" "$code $out"
contains "  data 밖의 DB 도 목록에 있음" "$tmp/outside/other.db"
out="$(echo 삭제 | "$deploy/cleanup.sh" 2>&1)"; code=$?
[ "$code" = 0 ] && ok "'삭제' 면 지움" || bad "'삭제' 면 지움" "$code $out"
for f in "$tmp/rec" "$tmp/data" "$tmp/outside/other.db" "$tmp/outside/other.db-wal"; do
  [ -e "$f" ] && bad "  지워짐: $f" || ok "  지워짐: ${f#$tmp/}"
done

echo
echo "통과 $pass, 실패 $fail"
[ "$fail" = 0 ]
