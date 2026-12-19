#!/usr/bin/env python3
"""srtmedic - "ESLint for subtitles".

Checks SubRip (.srt) and WebVTT (.vtt) subtitle files against readability
rules (ordering, overlap, duration, reading speed, line width and count,
gaps, numbering, encoding) and reports ESLint-style diagnostic codes.

    srtmedic check FILE...       diagnose; exit 1 if any error is found
    srtmedic fix FILE [-o OUT]   apply safe repairs (default OUT: FILE.fixed.srt)
    srtmedic shift FILE +/-SEC   move every cue (default OUT: FILE.shifted.srt)

Standard library only, single file. Exit codes: 0 clean, 1 errors found,
2 usage or input/output error. Thresholds default to broadcast-style Korean
timed-text guidelines (12 weighted CPS, 16 weighted chars per line, 2 lines,
0.83 s to 7 s per cue, at least 2 frames between cues) and can be adjusted
with --cps and --width.
"""
import argparse
import itertools
import os
import re
import sys
from collections import namedtuple

__version__ = "1.0.0"

MIN_DUR, MAX_DUR = 830, 7000             # ms: 0.83 s (20 frames at 24 fps) to 7 s per cue
GAP, MAX_LINES = 84, 2                   # ms: 2 frames at 24 fps (83.33, rounded up); max text lines
DEFAULT_CPS, DEFAULT_WIDTH = 12.0, 16.0  # weighted chars per second / per line
INF = 10 ** 12

# A timestamp: optional hours (WebVTT allows MM:SS.mmm), minutes, seconds and a
# 1-3 digit fraction after ',' or '.'. Two timestamps around '-->'; trailing
# key:value settings (SRT coordinates, WebVTT cue settings) are allowed.
TS = r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
TIME_RE = re.compile(rf"^\s*{TS}\s*-->\s*{TS}(?:\s+\S+:\S+)*\s*$")
INT_RE = re.compile(r"^\d{1,9}$")

# code -> (short name, one-line meaning). E = error (exit code 1),
# W = warning (reported by `check`, never changes the exit code; `fix` clears it).
CODES = {
    "E001": ("UNSORTED", "before previous cue start"), "E002": ("OVERLAP", "starts before previous ends"),
    "E003": ("NO_DURATION", "ends at or before start"), "E004": ("TOO_SHORT", "duration < 830 ms"),
    "E005": ("TOO_LONG", "duration > 7000 ms"), "E006": ("TOO_FAST", "CPS above the limit"),
    "E007": ("LINE_TOO_WIDE", "line wider than limit"), "E008": ("TOO_MANY_LINES", "more than 2 lines"),
    "E009": ("GAP_TOO_SMALL", "gap < 84 ms after prev"), "E010": ("EMPTY_CUE", "no visible text"),
    "E011": ("BAD_INDEX", "index != expected position"), "E012": ("BAD_BLOCK", "block without timing line"),
    "E013": ("NO_CUES", "no cues found in file"), "W001": ("LEGACY_ENCODING", "not UTF-8; fix writes UTF-8"),
    "W002": ("BOM", "UTF-8 BOM; fix strips it"), "W003": ("CRLF", "CR/CRLF; fix writes LF"),
}

Finding = namedtuple("Finding", "code pos detail")


class Cue:
    """One subtitle cue: idx (int or None), start/end in ms, lines = list of text lines."""
    __slots__ = ("idx", "start", "end", "lines")

    def __init__(self, idx, start, end, lines):
        self.idx, self.start, self.end, self.lines = idx, start, end, lines

    def text(self):
        """The cue text as one string (lines joined without separators)."""
        return "".join(self.lines)


def is_wide(ch):
    """True for CJK / fullwidth characters (weight 1.0); all other characters weigh 0.5."""
    return any(lo <= ord(ch) <= hi for lo, hi in ((0x1100, 0x115F), (0x2E80, 0xA4CF), (0xAC00, 0xD7A3),
                (0xF900, 0xFAFF), (0xFE30, 0xFE6F), (0xFF00, 0xFF60), (0xFFE0, 0xFFE6)))


def weight(text):
    """Weighted width: CJK 1.0 per character; Latin, digits, spaces, punctuation 0.5."""
    return sum(1.0 if is_wide(ch) else 0.5 for ch in text)


def ms(h, m, s, frac):
    """Convert regex time groups (hours, minutes, seconds, fraction) to integer milliseconds."""
    return ((int(h) if h else 0) * 3600 + int(m) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0")[:3])


def fmt_time(t):
    """Format integer milliseconds as HH:MM:SS,mmm (hours may exceed 99)."""
    if t < 0: return "-" + fmt_time(-t)
    h, rem = divmod(t, 3600000); m, rem = divmod(rem, 60000); s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def decode(raw, forced=None):
    """Decode bytes to text; returns (text, encoding, warnings).

    Order: forced encoding, UTF-8 BOM, UTF-16 (only with its BOM), strict UTF-8,
    strict CP949, then Latin-1 as a last resort. Undecodable bytes -> U+FFFD.
    """
    if forced: return raw.decode(forced, "replace"), forced, []
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", "replace"), "utf-8-sig", [("W002", "UTF-8 BOM present")]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16"), "utf-16", [("W001", "decoded as utf-16")]
        except UnicodeError: pass
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc), enc, ([] if enc == "utf-8" else [("W001", "decoded as cp949")])
        except UnicodeError: pass
    return raw.decode("latin-1"), "latin-1", [("W001", "decoded as latin-1")]


def parse(text, vtt=False):
    """Tolerant parser. Returns (cues, bad_block_lines, is_vtt). Never raises on odd text.

    Blocks are runs of non-blank lines. A block is a cue if it contains a line
    matching TIME_RE ('-->' with two timestamps); the line just before it is the
    index when it is a small integer, and every line after it is cue text.
    Blocks without a timing line are collected as bad blocks, not dropped or
    raised. WebVTT headers, NOTE, STYLE and REGION blocks are skipped.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    rows = text.split("\n")
    vtt = vtt or bool(rows and rows[0].lstrip().startswith("WEBVTT"))
    blocks = []
    for nonblank, grp in itertools.groupby(enumerate(rows, 1), key=lambda t: bool(t[1].strip())):
        items = list(grp)
        if nonblank:
            blocks.append((items[0][0], [row for _, row in items]))
    cues, bad = [], []
    for first, blk in blocks:
        head = blk[0].lstrip()
        if vtt and head.startswith(("NOTE", "STYLE", "REGION")): continue
        if vtt and head.startswith("WEBVTT"):
            k0 = next((i for i, row in enumerate(blk) if "-->" in row), 0)
            if not k0: continue
            blk = blk[k0 - 1:] if INT_RE.match(blk[k0 - 1].strip()) else blk[k0:]
        k = next((i for i, row in enumerate(blk) if "-->" in row), -1)
        m = TIME_RE.match(blk[k]) if k >= 0 else None
        if m is None: bad.append(first); continue
        g = m.groups()
        idx = blk[k - 1].strip() if k > 0 else ""
        cues.append(Cue(int(idx) if INT_RE.match(idx) else None, ms(*g[:4]), ms(*g[4:]),
                        [r.strip() for r in blk[k + 1:] if r.strip()]))
    return cues, bad, vtt


def load(path, encoding=None, vtt=False):
    """Read, decode and parse a file. Returns (cues, bad, is_vtt, encoding, warnings)."""
    with open(path, "rb") as fh: raw = fh.read()
    text, enc, warns = decode(raw, encoding)
    if "\r" in text: warns.append(("W003", "CR/CRLF line endings present"))
    cues, bad, is_vtt = parse(text, vtt or path.lower().endswith(".vtt"))
    return cues, bad, is_vtt, enc, warns


def lint(cues, bad=(), vtt=False, cps=DEFAULT_CPS, width=DEFAULT_WIDTH):
    """Run every rule; return a list of Finding(code, pos, detail). pos is 1-based or None."""
    out = [Finding("E012", None, f"block at line {no} has no valid timing line") for no in bad]

    def add(code, pos, detail):
        out.append(Finding(code, pos, detail))

    if not cues: add("E013", None, "no cues found in file")
    for i, c in enumerate(cues):
        pos, prev = i + 1, cues[i - 1] if i else None
        text, dur = c.text(), c.end - c.start
        if not vtt and c.idx != pos:
            add("E011", pos, f"index {c.idx if c.idx is not None else 'missing'}, expected {pos}")
        if prev and c.start < prev.start: add("E001", pos, f"starts {fmt_time(c.start)} before {fmt_time(prev.start)}")
        elif prev and c.start < prev.end: add("E002", pos, f"overlaps previous by {(prev.end - c.start) / 1000:.2f} s")
        elif prev and c.start - prev.end < GAP: add("E009", pos, f"gap {c.start - prev.end} ms < {GAP} ms")
        if not text.strip(): add("E010", pos, "empty cue"); continue
        if dur <= 0: add("E003", pos, f"duration {dur} ms (ends at or before start)")
        elif dur < MIN_DUR: add("E004", pos, f"{dur} ms < {MIN_DUR} ms")
        if dur > MAX_DUR: add("E005", pos, f"{dur} ms > {MAX_DUR} ms")
        speed = weight(text) * 1000.0 / dur if dur > 0 else 0.0
        if speed > cps + 1e-9:
            add("E006", pos, f"{speed:.1f} CPS > {cps:g} CPS ({weight(text):g} ch / {dur / 1000:.2f} s)")
        if len(c.lines) > MAX_LINES: add("E008", pos, f"{len(c.lines)} lines > {MAX_LINES}")
        widest = max(weight(line) for line in c.lines)
        if widest > width: add("E007", pos, f"line width {widest:g} > {width:g}")
    return out


def stats(cues):
    """Return (worst_cps, widest_line, most_lines) across all cues."""
    widest = max((weight(line) for c in cues for line in c.lines), default=0.0)
    most = max((len(c.lines) for c in cues), default=0)
    speeds = [weight(c.text()) * 1000.0 / (c.end - c.start) for c in cues if c.end > c.start]
    return max(speeds, default=0.0), widest, most


def wrap(text, width=DEFAULT_WIDTH):
    """Reflow text into 1-2 balanced lines no wider than width where words allow.

    Words are never split. If no split fits the width, the split with the
    smallest wider line wins; a single word stays on one line.
    """
    words = text.split()
    if not words: return []
    joined = " ".join(words)
    if len(words) == 1 or weight(joined) <= width: return [joined]
    best, key = None, None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        wa, wb = weight(a), weight(b)
        fits = wa <= width and wb <= width
        cand = (0 if fits else 1, abs(wa - wb) if fits else max(wa, wb), k)
        if key is None or cand < key: best, key = [a, b], cand
    return best


def fix_cues(cues, bad=(), width=DEFAULT_WIDTH, vtt=False):
    """Apply safe repairs; returns (new_cues, logs). Input cues are not modified.

    Steps: drop bad blocks and empty cues, sort by start, then repeat until
    stable: trim overlap (end = next.start - GAP), extend short cues within the
    free room, cut cues over MAX_DUR, re-wrap text over the line limits.
    Finally renumber 1..N. Nothing is invented: a cue with no room keeps its
    short duration, and reading speed is never "fixed" by rewriting text.
    """
    logs = [f"- line {no}: dropped malformed block (no timing line)" for no in bad]
    cur = [Cue(c.idx, c.start, c.end, list(c.lines)) for c in cues if c.text().strip()]
    logs += [f"- cue @{fmt_time(c.start)}: removed empty cue" for c in cues if not c.text().strip()]
    if any(a.start > b.start for a, b in zip(cur, cur[1:])):
        logs.append(f"- sorted {len(cur)} cues chronologically"); cur.sort(key=lambda c: (c.start, c.end))
    while True:
        changed, keep = False, []
        for i, c in enumerate(cur):
            nxt = cur[i + 1] if i + 1 < len(cur) else None
            limit = nxt.start - GAP if nxt else INF
            tag = fmt_time(c.start)
            if c.end > limit:
                logs.append(f"- cue @{tag}: trimmed end {fmt_time(c.end)} -> {fmt_time(limit)} (keeps {GAP} ms gap)")
                c.end, changed = limit, True
            if c.end - c.start < MIN_DUR:
                want = min(c.start + MIN_DUR, limit)
                if want <= c.start:
                    logs.append(f"- cue @{tag}: removed (no time before next cue)"); changed = True; continue
                if want > c.end:
                    logs.append(f"- cue @{tag}: extended end {fmt_time(c.end)} -> {fmt_time(want)} (min {MIN_DUR} ms)")
                    c.end, changed = want, True
            if c.end - c.start > MAX_DUR:
                logs.append(f"- cue @{tag}: cut end {fmt_time(c.end)} -> {fmt_time(c.start + MAX_DUR)} (max {MAX_DUR})")
                c.end, changed = c.start + MAX_DUR, True
            if len(c.lines) > MAX_LINES or max(weight(line) for line in c.lines) > width:
                new = wrap(" ".join(c.lines), width)
                if new != c.lines:
                    logs.append(f"- cue @{tag}: re-wrapped {len(c.lines)} -> {len(new)} line(s), widest "
                                f"{max((weight(line) for line in new), default=0.0):g}")
                    c.lines, changed = new, True
            keep.append(c)
        cur = keep
        if not changed: break
    for pos, c in enumerate(cur, 1):
        if c.idx != pos and not vtt:
            logs.append(f"- cue @{fmt_time(c.start)}: renumbered {c.idx if c.idx is not None else 'none'} -> {pos}")
        c.idx = pos
    return cur, logs


def shift_cues(cues, delta):
    """Shift every cue by delta ms. Cues ending at/before 0 are dropped; starts below 0 clamp to 0."""
    out, logs = [], []
    for c in cues:
        s, e = c.start + delta, c.end + delta
        if e <= 0:
            logs.append(f"- cue @{fmt_time(c.start)}: removed (would end at {fmt_time(e)})"); continue
        if s < 0:
            logs.append(f"- cue @{fmt_time(c.start)}: start clamped to 0 (trimmed {-s} ms)"); s = 0
        out.append(Cue(c.idx, s, e, list(c.lines)))
    if out and len(out) != len(cues): logs.append(f"- {len(out)} cue(s) kept, renumbered 1..{len(out)}")
    return out, logs


def parse_seconds(value):
    """Parse +/- seconds ('-0.5', '+1.25', '2') into integer milliseconds."""
    try:
        return int(round(float(value) * 1000))
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"not a number of seconds: {value!r}")


def render(cues):
    """Render cues as SubRip text: UTF-8-safe, LF line endings, no BOM."""
    return "\n".join(f"{i}\n{fmt_time(c.start)} --> {fmt_time(c.end)}\n" + "\n".join(c.lines) + "\n"
                     for i, c in enumerate(cues, 1))


def default_out(path, tag):
    """movie.srt -> movie.fixed.srt; anything else -> path.fixed.srt."""
    root, ext = os.path.splitext(path)
    return (root if ext.lower() in (".srt", ".vtt") else path) + f".{tag}.srt"


def die(msg):
    """Print an error to stderr and exit with status 2."""
    print(f"srtmedic: {msg}", file=sys.stderr)
    raise SystemExit(2)


def load_or_die(path, args):
    """load() with CLI-friendly error handling (exit 2 on unreadable path or bad encoding)."""
    try:
        return load(path, args.encoding, args.vtt)
    except (OSError, LookupError, ValueError) as exc:
        die(f"cannot read {path}: {getattr(exc, 'strerror', None) or exc}")


def write_out(dest, text):
    """Write UTF-8 bytes (no BOM, LF line endings) to dest; exit 2 on failure."""
    try:
        with open(dest, "wb") as fh: fh.write(text.encode("utf-8"))
    except OSError as exc:
        die(f"cannot write {dest}: {exc.strerror or exc}")


def print_finding(cues, f):
    """Print one finding line: cue position, start time, code, name and detail."""
    where = f"#{f.pos}" if f.pos else "file"
    when = fmt_time(cues[f.pos - 1].start) if f.pos else " " * 12
    print(f"  {where:<6}  {when}  {f.code} {CODES[f.code][0]:<15}  {f.detail}")


def show(path, cues, enc, vtt, warns, findings, cps, width):
    """Print one file's check report; return the number of error findings."""
    errs = [f for f in findings if f.code.startswith("E")]
    print(f"\n{path} - {len(cues)} cue(s), decoded as {enc}, {'WebVTT' if vtt else 'SubRip'}")
    for code, detail in warns:
        print(f"  file    {' ' * 12}  {code} {CODES[code][0]:<15}  {detail}")
    for f in findings:
        print_finding(cues, f)
    seen = sorted({w[0] for w in warns} | {f.code for f in findings})
    if seen:
        print("\n  Legend")
        for code in seen:
            print(f"    {code} {CODES[code][0]:<15}  {CODES[code][1]}")
    worst, widest, most = stats(cues)
    flagged = len({f.pos for f in errs if f.pos})
    print(f"\n  {'OK' if not errs else 'FAIL'}: {len(errs)} error(s) in {flagged} of {len(cues)} cue(s) | worst CPS "
          f"{worst:.1f} (max {cps:g}), widest line {widest:g} (max {width:g}), most lines {most}")
    return len(errs)


def cmd_check(args):
    """check FILE...: report diagnostics for each file; exit 1 on any error."""
    total = 0
    for path in args.files:
        cues, bad, vtt, enc, warns = load_or_die(path, args)
        total += show(path, cues, enc, vtt, warns, lint(cues, bad, vtt, args.cps, args.width), args.cps, args.width)
    if len(args.files) > 1: print(f"\n{len(args.files)} file(s), {total} error(s) total")
    return 1 if total else 0


def cmd_fix(args):
    """fix FILE: write a repaired copy, log every change; exit 1 if errors remain."""
    cues, bad, vtt, enc, warns = load_or_die(args.file, args)
    out, logs = fix_cues(cues, bad, args.width, vtt)
    dest = args.output or default_out(args.file, "fixed")
    write_out(dest, render(out))
    print(f"{args.file} -> {dest}")
    for line in logs or ["- no changes needed"]: print(line)
    print(f"- wrote {len(out)} cue(s) as UTF-8 (no BOM), LF" + (f" (decoded from {enc})" if enc != "utf-8" else ""))
    rest = lint(out, [], False, args.cps, args.width)
    print(f"Check after fix: {len(rest)} error(s) remain:" if rest else "Check after fix: 0 errors.")
    for f in rest: print_finding(out, f)
    return 1 if rest else 0


def cmd_shift(args):
    """shift FILE +/-SEC: move every cue and write a copy."""
    cues, bad, vtt, enc, warns = load_or_die(args.file, args)
    if not cues: print(f"{args.file}: no cues found in file", file=sys.stderr); return 1
    out, logs = shift_cues(cues, args.seconds)
    dest = args.output or default_out(args.file, "shifted")
    write_out(dest, render(out))
    print(f"{args.file} -> {dest}  (shift {args.seconds:+d} ms)")
    for line in [f"- line {no}: dropped malformed block (no timing line)" for no in bad] + logs: print(line)
    print(f"- wrote {len(out)} cue(s) as UTF-8 (no BOM), LF")
    return 0


def build_parser():
    """Build the argparse parser for the check / fix / shift commands."""
    p = argparse.ArgumentParser(prog="srtmedic", description=__doc__.split("\n")[0])
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cps", type=float, default=DEFAULT_CPS, help="max reading speed (default %(default)s)")
    common.add_argument("--width", type=float, default=DEFAULT_WIDTH, help="max line width (default %(default)s)")
    common.add_argument("--encoding", help="force input encoding (default: auto-detect)")
    common.add_argument("--vtt", action="store_true", help="treat input as WebVTT")
    ck = sub.add_parser("check", parents=[common], help="diagnose files; exit 1 on errors")
    ck.add_argument("files", nargs="+", metavar="FILE")
    fx = sub.add_parser("fix", parents=[common], help="apply safe repairs and write a new file")
    fx.add_argument("file", metavar="FILE")
    fx.add_argument("-o", "--output", help="output path (default FILE.fixed.srt)")
    sh = sub.add_parser("shift", parents=[common], help="shift every cue by +/-SEC seconds")
    sh.add_argument("file", metavar="FILE")
    sh.add_argument("seconds", type=parse_seconds, metavar="+/-SEC", help="offset in seconds, e.g. -0.5")
    sh.add_argument("-o", "--output", help="output path (default FILE.shifted.srt)")
    return p


def main(argv=None):
    """Entry point: parse arguments and dispatch to the command handler."""
    args = build_parser().parse_args(argv)
    try:
        return {"check": cmd_check, "fix": cmd_fix, "shift": cmd_shift}[args.cmd](args)
    except (KeyboardInterrupt, BrokenPipeError):
        return 130
    except Exception as exc:  # last-resort guard: never show a traceback to users
        print(f"srtmedic: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
