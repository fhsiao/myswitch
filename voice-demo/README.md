# Voice demo

    pjsua --SIP--> kam-demo --SIP--> fs-demo:5080 --WebSocket--> port 8765 on the Mac
      '-------------- RTP audio ----------'                        phase 1: receiver.py -> recordings/
                                                                   phase 2: bot.py      -> transcript.log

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

## Phase 2: transcripts

Needs `uv` and `openai/whisper-large-v3-turbo` in `~/workspace_fidelity/models/`.
Images do not change, so there is nothing to rebuild.

    ./demo.sh convert       # once: makes models/whisper-large-v3-turbo-mlx
    ./demo.sh bot           # terminal 1, instead of ./demo.sh receiver
    ./demo.sh up            # terminal 2, if the containers are not running
    ./demo.sh teststt       # or test5 / test6 / test7

    tail -f transcript.log
    grep from=1000 transcript.log

Each line: `<time> from=<caller> uuid=<call id> text: <sentence>`. Text appears after a
pause of 0.4 s; change it with `PAUSE_SECS=0.8 ./demo.sh bot`. Audio is not saved and
nothing leaves the Mac. `calls.log` has call start and end; `bot.log` has errors and timings.

Use your own recording: `./demo.sh wav my.wav "the words in it"`. Use another model:
`MODEL_SRC=~/workspace_fidelity/models/whisper-tiny ./demo.sh convert`, with the same
setting in front of `bot` and `teststt`.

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
| `cannot reach the bot` | Same as above, with `BOT_ARGS="--host 0.0.0.0" ./demo.sh bot` |
| `Failed to fetch ... 403` | The company mirror blocks that release. Try an earlier date: `CUTOFF=2026-11-30 ./demo.sh bot` |
| `the bot is running, but this test needs the receiver` | Only one of the two can use the port. Tests 1-4 need the receiver, 5-7 the bot |
| `NO MATCH` | Read the lines above it. Some wrong words are normal; 85% must be right |
| `NOT REGISTERED ... no answer` | `docker logs kam-demo` |
| `mod_audio_stream is not loaded` | `docker logs fs-demo 2>&1 \| grep -i audio_stream` |
| `CALL FAILED` | `./demo.sh logs`, or add `DEBUG=1` before the command for the full SIP trace |
| `no libfreeswitch-dev_*.deb` | `DEBS_DIR=/path/to/debs ./demo.sh fetch` |

After editing `kamailio/kamailio.cfg`, run `./demo.sh up` again. After editing
`freeswitch/conf/01_demo.xml`, run `./demo.sh build` first.

## Notes

- `fs-demo` must run the same FreeSWITCH version as the `libfreeswitch-dev` package.
- `mod_audio_stream` is AGPL-3.0, pinned to commit 85134c4. pjsip 2.18 is GPL-2.0-or-later.
- Each call starts with one text message,
  `uuid=...;from=...;to=...;rate=16000`, then 16-bit little-endian mono PCM.
