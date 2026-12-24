#!/usr/bin/env python3
"""Make the test WAV with the Mac's built-in speech, or convert one you have.

    python3 make_wav.py out.wav "Text to say"
    python3 make_wav.py out.wav --from my.wav     # 16-bit mono WAV

Writes a plain 16-bit mono WAV with one second of silence at each end, so the
first word is not lost while the call connects.
"""
import os
import subprocess
import sys
import tempfile
import wave


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out = sys.argv[1]
    tmp = None
    if sys.argv[2] == "--from":
        src = sys.argv[3]
    else:
        fd, tmp = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        src = tmp
        subprocess.run(["say", "-o", src, "--file-format=WAVE",
                        "--data-format=LEI16@16000", sys.argv[2]], check=True)
    try:
        with wave.open(src, "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            audio = w.readframes(w.getnframes())
    finally:
        if tmp:
            os.unlink(tmp)
    if (channels, width) != (1, 2) or rate not in (8000, 16000):
        sys.exit("Need a 16-bit mono WAV at 8000 or 16000 Hz; got %d channel(s), %d-bit, %d Hz"
                 % (channels, width * 8, rate))
    if not audio.strip(b"\0"):
        sys.exit("The source audio is silent or empty")
    pad = b"\0\0" * rate
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pad + audio + pad)
    print("%s: %.1f seconds at %d Hz" % (out, len(audio) / 2 / rate + 2, rate))


if __name__ == "__main__":
    main()
