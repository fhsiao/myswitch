#!/bin/bash
# Voice demo: pjsua -> kam-demo -> fs-demo -> receiver.py. Run ./demo.sh for help.
# Only touches containers named kam-demo and fs-demo.
set -euo pipefail
cd "$(dirname "$0")"

# ---- settings, override with e.g. DEBS_DIR=/path ./demo.sh fetch ----
NET=${NET:-voice}
PORT=${PORT:-8765}
DEBS_DIR=${DEBS_DIR:-$HOME/workspace_fidelity/fs-run/debs}
KAM_IMAGE=${KAM_IMAGE:-sip-engine:local}
FS_BASE=${FS_BASE:-freeswitch:local}
UBUNTU_BASE=${UBUNTU_BASE:-fcr.fmr.com/fmr-base/ubuntu:24}
MAC_HOST=${MAC_HOST:-host.docker.internal}
MAS_COMMIT=85134c418974951992eda10d2ee6ae6e475a9aa4
PJ_TAG=2.18
WAV=audio/test.wav
TEXT="Hello, this is a test call from extension one thousand. I would like to check my account balance. My reference number is four seven two nine. Thank you."

say_()  { printf '\n==> %s\n' "$*"; }
die()   { printf 'PROBLEM: %s\n' "$*" >&2; exit 1; }
fscli() { docker exec fs-demo fs_cli -x "$1"; }
need()  { docker image inspect "$1" >/dev/null 2>&1 || die "image $1 not found. $2"; }
running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }
mac_ip() {  # the Mac's address as containers see it
  docker run --rm --network "$NET" --entrypoint getent freeswitch:demo ahostsv4 "$MAC_HOST" \
    | awk 'NR==1{print $1}'
}

cmd_fetch() {
  say_ "FreeSWITCH headers from your build"
  local deb
  deb=$(ls -t "$DEBS_DIR"/libfreeswitch-dev_*.deb 2>/dev/null | head -1) || true
  [ -n "$deb" ] || die "no libfreeswitch-dev_*.deb in $DEBS_DIR (set DEBS_DIR)"
  mkdir -p freeswitch/debs freeswitch/src pjsua/src
  rm -f freeswitch/debs/*.deb
  cp "$deb" freeswitch/debs/ && basename "$deb"

  say_ "mod_audio_stream source ($MAS_COMMIT)"
  local m=freeswitch/src/mod_audio_stream
  [ -d $m/.git ] || git clone -q https://github.com/amigniter/mod_audio_stream.git $m
  git -C $m cat-file -e "$MAS_COMMIT" 2>/dev/null || git -C $m fetch -q origin
  git -C $m -c advice.detachedHead=false checkout -q "$MAS_COMMIT"
  git -C $m submodule --quiet update --init --recursive
  git -C $m log -1 --format='%h %cs %s'

  say_ "pjsip source ($PJ_TAG)"
  [ -d pjsua/src/pjproject/.git ] || git -c advice.detachedHead=false clone -q --depth 1 \
    --branch "$PJ_TAG" https://github.com/pjsip/pjproject.git pjsua/src/pjproject
  git -C pjsua/src/pjproject log -1 --format='%h %cs'
}

cmd_build() {
  need "$FS_BASE" "This is the FreeSWITCH image you built in fs-run."
  need "$KAM_IMAGE" "Build it in spark-engine/sip-engine."
  ls freeswitch/debs/*.deb freeswitch/src/mod_audio_stream/libs/libwsc/CMakeLists.txt \
     pjsua/src/pjproject/configure >/dev/null 2>&1 || die "run ./demo.sh fetch first"
  say_ "freeswitch:demo"
  docker build ${BUILD_ARGS:-} --build-arg BASE="$FS_BASE" -t freeswitch:demo freeswitch
  say_ "pjsua:demo"
  docker build ${BUILD_ARGS:-} --build-arg BASE="$UBUNTU_BASE" -t pjsua:demo pjsua
}

cmd_up() {
  need freeswitch:demo "Run ./demo.sh build first."
  need "$KAM_IMAGE" "Build it in spark-engine/sip-engine."
  docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
  cmd_down >/dev/null
  local ip; ip=$(mac_ip) || true
  [ -n "$ip" ] || die "containers cannot resolve $MAC_HOST"
  say_ "fs-demo (streams to ws://$ip:$PORT/)"
  docker run -dit --name fs-demo --network "$NET" -e DEMO_WS_URL="ws://$ip:$PORT/" \
    -v "$PWD/audio:/demo/audio:ro" freeswitch:demo >/dev/null
  local i
  for ((i = 0; i < 60; i++)); do
    fscli "sofia status profile external" 2>/dev/null | grep -q 5080 && break
    running fs-demo || { docker logs --tail 30 fs-demo; die "fs-demo stopped"; }
    sleep 1
  done
  [ $i -lt 60 ] || die "fs-demo did not start. Look at: docker logs fs-demo"
  say_ "kam-demo"
  docker run -d --name kam-demo --network "$NET" -v "$PWD/kamailio:/demo:ro" \
    --entrypoint /usr/sbin/kamailio "$KAM_IMAGE" -DD -E -f /demo/kamailio.cfg -m 64 -M 8 >/dev/null
  for ((i = 0; i < 20; i++)); do
    docker exec kam-demo kamcmd core.uptime >/dev/null 2>&1 && break
    running kam-demo || { docker logs --tail 30 kam-demo; die "kam-demo stopped"; }
    sleep 1
  done
  [ $i -lt 20 ] || die "kam-demo did not answer. Look at: docker logs kam-demo"
  cmd_status
}

cmd_down() { docker rm -f kam-demo fs-demo 2>/dev/null || true; }

cmd_status() {
  docker ps -a --filter name=-demo --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
  echo "Module loaded:  $(fscli 'module_exists mod_audio_stream')"
  echo "SIP address:    $(fscli 'sofia status' | awk '$1=="external" && $2=="profile"{print $3, $4}')"
  echo "Registered:     $(docker exec kam-demo kamcmd ul.dump 2>/dev/null | awk '/AoR:/{print $2}' | sort -u | tr '\n' ' ')"
}

cmd_wav() {
  mkdir -p audio
  if [ $# -gt 0 ]; then python3 tools/make_wav.py $WAV --from "$1"
  else python3 tools/make_wav.py $WAV "$TEXT"; fi
}

cmd_receiver() { exec python3 tools/receiver.py --port "$PORT" ${RECEIVER_ARGS:-}; }

receiver_ok() {
  local ip; ip=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' fs-demo \
    | sed -n 's#^DEMO_WS_URL=ws://\([^:]*\):.*#\1#p')
  docker exec fs-demo bash -c "exec 3<>/dev/tcp/$ip/$PORT && printf 'GET / HTTP/1.1\r\n\r\n' >&3 && timeout 3 cat <&3" \
    2>/dev/null | grep -q 'receiver ok' \
    || die "fs-demo cannot reach the receiver at $ip:$PORT. Is ./demo.sh receiver running in another terminal?"
}

newest() { ls -t recordings/*.wav 2>/dev/null | head -1; }
check_new() {  # name of the newest recording before the call
  local rec i
  for ((i = 0; i < 20; i++)); do
    rec=$(newest) || true
    [ "$rec" != "$1" ] && grep -q "END .*file=$rec" calls.log 2>/dev/null && break
    sleep 0.5
  done
  [ "$rec" != "$1" ] || die "no new recording. Look at: docker logs fs-demo | grep -i stream"
  tail -1 calls.log
  python3 tools/compare_wav.py $WAV "$rec"
}

cmd_test1() {
  say_ "Test 1: the module is linked and loaded"
  docker exec fs-demo sh -c 'ldd "$(find / -name mod_audio_stream.so -not -path "/proc/*" 2>/dev/null | head -1)"' \
    | grep -E 'freeswitch|event|speex|not found' || true
  [ "$(fscli 'module_exists mod_audio_stream')" = true ] || die "mod_audio_stream is not loaded"
  fscli "show api" | grep '^uuid_audio_stream' | cut -c1-60
  echo PASS
}

cmd_test2() {
  say_ "Test 2: a call inside FreeSWITCH reaches the receiver"
  [ -f $WAV ] || die "run ./demo.sh wav first"
  receiver_ok
  local before; before=$(newest) || true
  fscli "originate {origination_caller_id_number=internal,ignore_early_media=true}loopback/9000/public &playback(/demo/$WAV)"
  echo "Playing the WAV..."
  sleep "$(python3 -c "import wave;w=wave.open('$WAV');print(int(w.getnframes()/w.getframerate())+1)")"
  check_new "$before"
  echo PASS
}

phone() { docker run --rm --network "$NET" -v "$PWD/audio:/demo/audio:ro" \
            -e CODEC="${CODEC:-G722}" -e DEBUG="${DEBUG:-}" pjsua:demo "$@"; }

cmd_test3() {
  say_ "Test 3: logins"
  local u
  for u in 1000 2000 3000 4000; do phone register $u $u || die "$u could not register"; done
  if phone register 1000 wrong; then die "a wrong password was accepted"; fi
  if phone register 5000 5000; then die "an unknown user was accepted"; fi
  echo "PASS (the last two must say NOT REGISTERED)"
}

# shellcheck disable=SC2120
cmd_test4() {
  local user=${1:-1000}
  say_ "Test 4: $user registers, calls 9000 and plays the WAV"
  [ -f $WAV ] || die "run ./demo.sh wav first"
  receiver_ok
  local before; before=$(newest) || true
  phone call "$user" "$user" 9000 /demo/$WAV
  check_new "$before"
  echo PASS
}

cmd_call()  { [ $# = 2 ] || die "usage: ./demo.sh call USER NUMBER"; phone call "$1" "$1" "$2" /demo/$WAV; }
cmd_phone() { local u=${1:-1000}; docker run --rm -it --network "$NET" -v "$PWD/audio:/demo/audio:ro" pjsua:demo console "$u" "$u"; }
cmd_logs()  { docker logs kam-demo 2>&1 | grep DEMO | tail -20 || true
              docker logs fs-demo 2>&1 | grep -E 'DEMO|audio_stream' | tail -20 || true; }
cmd_test()  { cmd_test1; cmd_test2; cmd_test3; cmd_test4; }

cmd_help() { cat <<'H'
Set up, once:
  ./demo.sh fetch         copy the headers and download the two sources
  ./demo.sh build         build freeswitch:demo and pjsua:demo
  ./demo.sh wav [file]    make audio/test.wav with the Mac's voice, or from your own WAV
Run:
  ./demo.sh receiver      start the Python receiver; leave it open in its own terminal
  ./demo.sh up            start fs-demo and kam-demo
  ./demo.sh test          all four checks, or test1 / test2 / test3 / test4 [user]
  ./demo.sh call 2000 9000
  ./demo.sh phone 1000    interactive pjsua menu
Look:
  ./demo.sh status | logs
  tail -f calls.log       grep from=1000 calls.log
Stop:
  ./demo.sh down          removes kam-demo and fs-demo only
H
}

c=${1:-help}; [ $# -gt 0 ] && shift
declare -F "cmd_$c" >/dev/null || { cmd_help; exit 1; }
"cmd_$c" ${1+"$@"}
