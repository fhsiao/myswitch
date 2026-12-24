#!/bin/bash
# Runs inside pjsua:demo.
#   phone.sh register USER PASSWORD
#   phone.sh call     USER PASSWORD NUMBER WAV
#   phone.sh console  USER PASSWORD             (interactive pjsua menu)
set -u
mode=$1 user=$2 pass=$3
server=${SIP_SERVER:-kam-demo}
codec=${CODEC:-G722}
log=/tmp/pjsua.log
args=(--id "sip:$user@$server" --registrar "sip:$server" --realm '*' --username "$user"
      --password "$pass" --null-audio --no-vad --no-tcp --local-port 5060 --reg-timeout 300)
for c in speex/16000 speex/8000 speex/32000 iLBC GSM PCMU PCMA G722; do
  [ "$c" = "$codec" ] || args+=(--dis-codec "$c")
done

if [ "$mode" = console ]; then exec pjsua "${args[@]}"; fi

[ "$mode" = call ] && args+=(--play-file "$5" --auto-play-hangup)

# pjsua reads its menu from this pipe, so commands can be sent as things happen
mkfifo /tmp/in; exec 3<>/tmp/in
stdbuf -oL pjsua "${args[@]}" --app-log-level 4 < /tmp/in > "$log" 2>&1 &
pid=$!

wait_for() {  # seconds, pattern
  local i
  for ((i = 0; i < $1 * 5; i++)); do
    grep -qE "$2" "$log" && return 0
    kill -0 $pid 2>/dev/null || return 1
    sleep 0.2
  done
  return 1
}
finish() {
  echo q >&3
  for _ in $(seq 25); do kill -0 $pid 2>/dev/null || break; sleep 0.2; done
  kill $pid 2>/dev/null
  [ "$1" = 0 ] || [ -z "${DEBUG:-}" ] || cat "$log"
  exit "$1"
}

wait_for 10 'registration success, status=200|SIP registration (failed|error)'
if grep -q 'registration success, status=200' "$log"; then
  echo "REGISTERED      $user"
else
  why=$(grep -oE 'SIP registration (failed|error).*' "$log" | tail -1)
  echo "NOT REGISTERED  $user  (${why:-no answer from $server})"
  finish 1
fi
[ "$mode" = call ] || finish 0

printf 'm\nsip:%s@%s\n' "$4" "$server" >&3
wait_for 15 'state changed to CONFIRMED|Call [0-9]+ is DISCONNECTED'
if grep -q 'state changed to CONFIRMED' "$log"; then
  echo "CONNECTED       $user -> $4, playing the WAV"
else
  why=$(grep -oE 'DISCONNECTED \[reason=.*' "$log" | tail -1)
  echo "CALL FAILED     $user -> $4  ${why:-no answer}"
  finish 1
fi
if wait_for 310 'Call [0-9]+ is DISCONNECTED'; then
  sent=$(grep -E 'audio .*(G722|PCMU|PCMA|speex|GSM|iLBC)' "$log" | tail -1 | grep -oE 'audio [^,]*' | head -1)
  echo "ENDED           ${sent:-}"
  finish 0
fi
echo "The call did not end by itself"
finish 1
