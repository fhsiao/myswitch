#!/usr/bin/env python3
"""Check that a recording contains the WAV that was played.

    python3 compare_wav.py played.wav recorded.wav

Compares loudness over time in 20 ms steps, so it works across codecs and
sample rates. Exits 0 on a match (score 0.90 or higher), 1 otherwise.
"""
import array
import math
import sys
import wave


def envelope(path):
    with wave.open(path, "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            sys.exit("%s is not 16-bit mono" % path)
        rate = w.getframerate()
        s = array.array("h", w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        s.byteswap()
    n = rate // 50
    return [math.sqrt(sum(x * x for x in s[i:i + n]) / n) for i in range(0, len(s) - n + 1, n)]


def score(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    ref, rec = envelope(sys.argv[1]), envelope(sys.argv[2])
    # drop the silence around the speech, so all of the speech must be present
    loud = [i for i, x in enumerate(ref) if x > max(ref) * 0.02]
    if not loud:
        sys.exit("The played WAV is silent")
    ref = ref[loud[0]:loud[-1] + 1]
    if len(rec) < len(ref):
        print("NO MATCH: recording has %.1f s, the speech is %.1f s" % (len(rec) / 50, len(ref) / 50))
        sys.exit(1)
    best, at = max((score(ref, rec[i:i + len(ref)]), i) for i in range(len(rec) - len(ref) + 1))
    ok = best >= 0.90
    print("%s: score %.3f, %.1f s of speech found at %.1f s" % (
        "MATCH" if ok else "NO MATCH", best, len(ref) / 50, at / 50))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
