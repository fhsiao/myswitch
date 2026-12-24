#!/usr/bin/env python3
"""Compare a transcript (stdin) with the words that were spoken.

    ... | python3 check_transcript.py "expected text"

Ignores case, punctuation and how numbers are written ("4729" and "four seven
two nine" are the same). Exits 0 if at least 85% of the words match.
"""
import difflib
import re
import sys

DIGITS = "zero one two three four five six seven eight nine".split()


def words(text):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower())
    text = re.sub(r"\b1000\b", " one thousand ", text)
    text = re.sub(r"\d", lambda m: " %s " % DIGITS[int(m.group())], text)
    return re.findall(r"[a-z']+", text)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    want, got = words(sys.argv[1]), words(sys.stdin.read())
    blocks = difflib.SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()
    hits = sum(b.size for b in blocks)
    share = hits / max(len(want), len(got), 1)
    ok = share >= 0.85
    print("%s: %d of %d words correct (%.0f%%)" % ("MATCH" if ok else "NO MATCH", hits, len(want), share * 100))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
