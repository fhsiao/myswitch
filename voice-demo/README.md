# Voice demo, phase 1

    pjsua --SIP--> kam-demo --SIP--> fs-demo:5080 --WebSocket--> receiver.py (Mac)
      '-------------- RTP audio ----------'                        '-> recordings/, calls.log

| Extension | Password | | Number | What happens |
|---|---|---|---|---|
| 1000 | 1000 | | 9000 | streams the caller's audio to the receiver |
| 2000 | 2000 | | 9196 | echo test |
| 3000 | 3000 | | other | rejected with 404 |
| 4000 | 4000 | | | |

Needs `freeswitch:local`, `sip-engine:local` and Colima running. No sudo, no published
ports. `kam` and `fs` are never touched. Demo only: the passwords are not secret.

## Set up, once

    ./demo.sh fetch     # headers from ~/workspace_fidelity/fs-run/debs, two sources from GitHub
    ./demo.sh build     # freeswitch:demo and pjsua:demo
    ./demo.sh wav       # audio/test.wav, spoken by the Mac

If macOS will not run `./demo.sh`, use `bash demo.sh ...`.
If `wav` fails, use the included one: `./demo.sh wav audio/sample.wav`.

## Run

Terminal 1, leave it open:

    ./demo.sh receiver

Terminal 2:

    ./demo.sh up
    ./demo.sh test

Expected at the end:

    REGISTERED      1000
    CONNECTED       1000 -> 9000, playing the WAV
    ENDED           audio G722 @16kHz
    ... END   from=1000 ... seconds=11.4 ... file=recordings/...wav
    MATCH: score 0.995, 8.8 s of speech found at 1.0 s
    PASS

A score of 0.90 or higher is a match. In test 3 the last two logins must fail.

## Look around

    tail -f calls.log
    grep from=1000 calls.log
    ./demo.sh logs                              # what Kamailio and FreeSWITCH did
    ./demo.sh call 2000 9000
    CODEC=PCMU ./demo.sh test4                  # G.711, like a phone line
    ./demo.sh phone 1000                        # interactive pjsua: m = call, h = hang up, q = quit
    docker exec kam-demo kamcmd ul.dump         # who is registered now
    docker exec -it fs-demo fs_cli
    ./demo.sh down

## If something fails

| Message | What to do |
|---|---|
| `fs-demo cannot reach the receiver` | Is the receiver running? If it is, stop it and try `RECEIVER_ARGS="--host 0.0.0.0" ./demo.sh receiver`. That also opens port 8765 to your local network, so stop it when you finish |
| `NOT REGISTERED ... no answer` | `docker logs kam-demo` |
| `mod_audio_stream is not loaded` | `docker logs fs-demo 2>&1 \| grep -i audio_stream` |
| `CALL FAILED` | `./demo.sh logs`, or add `DEBUG=1` before the command for the full SIP trace |
| `no libfreeswitch-dev_*.deb` | `DEBS_DIR=/path/to/debs ./demo.sh fetch` |

After editing `kamailio/kamailio.cfg`, run `./demo.sh up` again. After editing
`freeswitch/conf/01_demo.xml`, run `./demo.sh build` first.

## Notes

- `fs-demo` must run the same FreeSWITCH version as the `libfreeswitch-dev` package.
- `mod_audio_stream` is AGPL-3.0, pinned to commit 85134c4. pjsip 2.18 is GPL-2.0-or-later.
- Phase 2 replaces `receiver.py` on the same port. Each call starts with one text message,
  `uuid=...;from=...;to=...;rate=16000`, then 16-bit little-endian mono PCM.
