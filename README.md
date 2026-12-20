# srtmedic — ESLint for subtitles

**Code Olympics Winter Championship 2026 · Sprint lane · `srtmedic.py` 282 of 300 counted lines · Python 3 standard library only**

`srtmedic` checks SubRip (`.srt`) and WebVTT (`.vtt`) subtitle files the way ESLint checks source code: every cue is tested against readability rules, each problem is reported with a diagnostic code (`E001`–`E013`), and the exit code lets a script or CI pipeline reject a bad subtitle file. `fix` repairs what can be repaired safely and logs every single change; `shift` offsets a whole file for sync correction.

**One file, zero dependencies, 282 lines.** Run it straight from a clone:

```console
$ python3 srtmedic.py check tests/fixtures/demo_broken.srt           # diagnose (exit 1)
$ python3 srtmedic.py fix   tests/fixtures/demo_broken.srt           # repair -> demo_broken.fixed.srt
$ python3 srtmedic.py shift tests/fixtures/demo_broken.fixed.srt -0.5  # move all cues -0.5 s
$ python3 -m unittest discover -s tests                              # 89 tests
```

---

## 1. Why it exists

AI-generated subtitles and short-form captions are almost always born broken — and the same six defects show up every week: overlapping or out-of-order cues, reading speed above what a viewer can follow, lines wider than the frame, cues that flash for a fraction of a second, legacy CP949/BOM/CRLF encodings that break web players, and a global timing offset after trimming a clip.

Subtitle editors are heavy GUIs, and broadcast/OTT readability guides are PDFs. There was no `lint` for subtitle files: no diagnostic codes, no exit status for a pipeline, no one-command fix. I build AI videos and captions in my own time (a monthly contest + captions workflow) and had just fixed a subtitle/voice mismatch by hand when this hackathon started. `srtmedic` turns that weekly chore into a linter.

## 2. What it checks

Defaults are modelled on the **Netflix Korean Timed Text Style Guide (Adult)** — 16 characters per line counting Korean as 1 and Latin letters, digits, spaces and punctuation as 0.5; 12 CPS; 2 lines; 20 frames minimum (~0.83 s); 7 s maximum; 2 frames minimum gap. See <https://studiopartner.netflix.net/studio/korean-timed-text-style-guide>. Every threshold is adjustable with `--cps` and `--width`; the rest are constants at the top of the file.

| Code | Name | Rule (default) | Fixed by `fix`? |
|---|---|---|---|
| `E001` | `UNSORTED` | cue starts before the previous cue starts | yes (sort) |
| `E002` | `OVERLAP` | cue starts before the previous cue ends | yes (trim to next start − 84 ms) |
| `E003` | `NO_DURATION` | cue ends at or before it starts | yes (extend to 830 ms if there is room) |
| `E004` | `TOO_SHORT` | duration < 830 ms (20 frames at 24 fps) | yes, when there is free room before the next cue |
| `E005` | `TOO_LONG` | duration > 7000 ms | yes (cut to 7000 ms) |
| `E006` | `TOO_FAST` | reading speed > 12 CPS (weighted characters per second) | **no** — reported; a too-short cue may still pass after E004 is fixed |
| `E007` | `LINE_TOO_WIDE` | a line is wider than 16 weighted characters | yes (re-wrap to ≤ 2 lines, words never split) |
| `E008` | `TOO_MANY_LINES` | more than 2 text lines | yes (re-wrap to ≤ 2 lines) |
| `E009` | `GAP_TOO_SMALL` | gap after the previous cue < 84 ms (2 frames) | yes (trim previous end) |
| `E010` | `EMPTY_CUE` | cue has no visible text | yes (remove) |
| `E011` | `BAD_INDEX` | index is not the expected sequence number (or missing) | yes (renumber 1..N) |
| `E012` | `BAD_BLOCK` | block without a valid timing line (block is kept and reported, never crashes) | yes (drop, logged) |
| `E013` | `NO_CUES` | file contains no cues | no |
| `W001` | `LEGACY_ENCODING` | input was not UTF-8 (decoded as UTF-16/CP949/Latin-1) | `fix` writes UTF-8 |
| `W002` | `BOM` | UTF-8 byte-order mark present | `fix` strips it |
| `W003` | `CRLF` | CR/CRLF line endings present | `fix` writes LF |

`E###` findings make `check` exit **1**; `W###` warnings are printed in the report but never change the exit code. `fix` always writes UTF-8 without BOM and LF line endings.

**Weighted characters:** CJK and fullwidth characters count **1.0**; Latin letters, digits, spaces and punctuation count **0.5**. The same weight function is used for reading speed (CPS) and line width, so one rule explains both numbers.

**Input detection:** `--encoding` (forced) → UTF-8 BOM → UTF-16 (only with its BOM) → strict UTF-8 → strict CP949 → Latin-1 as a last resort. WebVTT is auto-detected from a `WEBVTT` header or `.vtt` extension (or forced with `--vtt`); `NOTE`, `STYLE`, `REGION` and header metadata blocks are skipped and VTT cues are written out as SubRip.

## 3. Usage

```text
srtmedic check FILE...       diagnose; exit 1 if any error is found
                             options: --cps N  --width N  --encoding ENC  --vtt
srtmedic fix FILE [-o OUT]   apply safe repairs (default OUT: FILE.fixed.srt)
                             options: --cps N  --width N  --encoding ENC  --vtt
srtmedic shift FILE +/-SEC   move every cue (default OUT: FILE.shifted.srt)
                             options: --encoding ENC  --vtt  -o OUT
```

* **Exit codes:** `0` clean (or only warnings), `1` errors found (for `fix`: errors remain after fixing), `2` usage / input-output error.
* `fix` and `shift` never overwrite the input unless you pass `-o` pointing at it; they write UTF-8 bytes with LF line endings.
* `fix` is **idempotent**: running it again on its own output changes nothing and prints `- no changes needed`.
* `shift` drops cues that would end at or before 0 (logged) and clamps a start that dips below 0 to `00:00:00,000` (logged). `-0.5` works as a positional argument.

## 4. Before / after

A real run of `check` on `tests/fixtures/demo_broken.srt` (copied to `demo.srt` — a subtitle with every class of defect), then `fix`, then `check` again. This is the actual terminal output (the legend and the repeated renumber lines are abbreviated here; the full output is in the demo video):

```console
$ python3 srtmedic.py check demo.srt
demo.srt - 11 cue(s), decoded as utf-8, SubRip
  file                  E012 BAD_BLOCK        block at line 38 has no valid timing line
  #1      00:00:00,300  E007 LINE_TOO_WIDE    line width 19.5 > 16
  #2      00:00:02,100  E011 BAD_INDEX        index 3, expected 2
  #2      00:00:02,100  E002 OVERLAP          overlaps previous by 0.20 s
  #3      00:00:03,800  E011 BAD_INDEX        index 4, expected 3
  #4      00:00:04,900  E011 BAD_INDEX        index 5, expected 4
  #4      00:00:04,900  E009 GAP_TOO_SMALL    gap 10 ms < 84 ms
  #4      00:00:04,900  E004 TOO_SHORT        700 ms < 830 ms
  #4      00:00:04,900  E006 TOO_FAST         12.9 CPS > 12 CPS (9 ch / 0.70 s)
  #5      00:00:09,000  E011 BAD_INDEX        index 7, expected 5
  #6      00:00:08,000  E011 BAD_INDEX        index 2, expected 6
  #6      00:00:08,000  E001 UNSORTED         starts 00:00:08,000 before 00:00:09,000
  #6      00:00:08,000  E004 TOO_SHORT        400 ms < 830 ms
  #7      00:00:11,000  E011 BAD_INDEX        index 8, expected 7
  #7      00:00:11,000  E005 TOO_LONG         9000 ms > 7000 ms
  #8      00:00:19,500  E011 BAD_INDEX        index 9, expected 8
  #8      00:00:19,500  E002 OVERLAP          overlaps previous by 0.50 s
  #8      00:00:19,500  E010 EMPTY_CUE        empty cue
  #9      00:00:21,500  E011 BAD_INDEX        index 10, expected 9
  #9      00:00:21,500  E008 TOO_MANY_LINES   3 lines > 2
  #10     00:00:23,500  E011 BAD_INDEX        index 11, expected 10
  #10     00:00:23,500  E007 LINE_TOO_WIDE    line width 16.5 > 16
  #11     00:00:26,500  E011 BAD_INDEX        index 12, expected 11
  #11     00:00:26,500  E003 NO_DURATION      duration 0 ms (ends at or before start)

  Legend
    E001 UNSORTED         before previous cue start
    E002 OVERLAP          starts before previous ends
    ...  (12 legend lines in total: one per code seen in this report) ...

  FAIL: 24 error(s) in 11 of 11 cue(s) | worst CPS 12.9 (max 12), widest line 19.5 (max 16), most lines 3
$ echo $?
1

$ python3 srtmedic.py fix demo.srt
demo.srt -> demo.fixed.srt
- line 38: dropped malformed block (no timing line)
- cue @00:00:19,500: removed empty cue
- sorted 10 cues chronologically
- cue @00:00:00,300: trimmed end 00:00:02,300 -> 00:00:02,016 (keeps 84 ms gap)
- cue @00:00:00,300: re-wrapped 1 -> 2 line(s), widest 10
- cue @00:00:03,800: trimmed end 00:00:04,890 -> 00:00:04,816 (keeps 84 ms gap)
- cue @00:00:04,900: extended end 00:00:05,600 -> 00:00:05,730 (min 830 ms)
- cue @00:00:08,000: extended end 00:00:08,400 -> 00:00:08,830 (min 830 ms)
- cue @00:00:11,000: cut end 00:00:20,000 -> 00:00:18,000 (max 7000)
- cue @00:00:21,500: re-wrapped 3 -> 1 line(s), widest 10.5
- cue @00:00:23,500: re-wrapped 1 -> 2 line(s), widest 8
- cue @00:00:26,500: extended end 00:00:26,500 -> 00:00:27,330 (min 830 ms)
- cue @00:00:02,100: renumbered 3 -> 2
  ... (9 renumber lines) ...
- wrote 10 cue(s) as UTF-8 (no BOM), LF
Check after fix: 0 errors.
$ echo $?
0

$ python3 srtmedic.py check demo.fixed.srt
demo.fixed.srt - 10 cue(s), decoded as utf-8, SubRip

  OK: 0 error(s) in 0 of 10 cue(s) | worst CPS 11.1 (max 12), widest line 10.5 (max 16), most lines 2
```

For example, cue 4 was `00:00:04,900 --> 00:00:05,600 / 그런데 이게 말이죠` — 700 ms for 9 weighted characters, i.e. 12.9 CPS (`E004` + `E006`). `fix` extended it into the free space to 830 ms, which drops it to 10.8 CPS. Cue 1 was re-wrapped at a word boundary into two balanced lines (9.0 / 10.0 weighted characters), and its end was trimmed 200 ms so it keeps a clean 84 ms gap to cue 2.

## 5. Design decisions

1. **Why Sprint (300 lines, standard library only).** The Sprint constraint is the feature. A single 282-line file with no dependencies can be read top to bottom, run from a fresh clone with `python3 srtmedic.py …` (no install, no network, no keys), and explained line by line by its author. The size limit forced the design to stay one clear pipeline: `decode → parse → lint → fix → render`, with pure functions that are directly testable.
2. **Why weighted characters (CJK 1.0, everything else 0.5).** Korean timed-text guidelines measure "characters" as display width, not code points: a Hangul syllable is about twice as wide as a Latin letter, and spaces/punctuation about half. One `weight()` function feeds both line width (`E007`, `--width 16`) and reading speed (`E006`, `--cps 12`), so the README only has to explain one number. Anything narrower than half a fullwidth glyph (Latin letters, digits, spaces, ASCII punctuation) counts 0.5; CJK and fullwidth punctuation count 1.0.
3. **Why 2 frames (84 ms) minimum gap, 830 ms minimum, 7000 ms maximum.** A cue that appears on the same frame the previous one disappears reads as a flash cut; two frames at 24 fps is the smallest gap that reads as a clean boundary. 2 × 1000/24 = 83.33 ms, rounded **up** to 84 ms so millisecond rounding can never dip below two frames. 830 ms is 20 frames (the shortest exposure that is readable), and 7 s is the upper limit before a cue feels stale and should be split.
4. **Why line breaks only at whitespace.** Splitting a Korean word in the middle (agglutinative endings, particles) is a readability error, and `fix` must never make text harder to read than it found it. `wrap()` only tries word boundaries, so it collapses extra whitespace and weights the two candidate lines, picking the split whose lines are both ≤ the limit and as equal as possible; if no split fits (a single word wider than 16, or text wider than 2 × 16), the words stay whole and `E007` is left for a human. Re-wrapping happens only when a limit is actually violated, so an already good two-line cue is left untouched.
5. **Why no automatic sync and no auto-fix for reading speed.** `fix` never moves a cue's start and never rewrites words: it only uses *free room* (a cue's end can move into space that no later cue occupies). Reading speed that is still too high, and a subtitles-vs-voice offset, are judgements about speech that need a human or a speech-aligned model. `srtmedic` reports `E006` instead of guessing, and offers `shift` for a deliberate, logged offset. In the same spirit, if a cue has no room to reach 830 ms (the next cue starts too early), it stays short and `check` keeps reporting `E004` rather than deleting content; the only time a cue is dropped is when it would have zero or negative duration even after trimming.

## 6. Tests

```console
$ python3 -m unittest discover -s tests
.........................................................................................
----------------------------------------------------------------------
Ran 89 tests in 1.1s

OK
```

* **89 spec-based tests** (expected values written from the specification — parser tolerance, every diagnostic code with positive/negative/boundary cases, line wrap balance, fix amounts, idempotency, shift clamping/deletion, CLI exit codes, output encoding).
* **Fuzzing:** one test feeds 500 random byte blobs (plus structured junk: broken arrows, BOMs, lone CRs, huge numbers) to `check`, `fix` and `shift` (1,500 CLI invocations). Nothing may raise a traceback or an internal error, every exit code must be 0/1/2, and every file written must be valid UTF-8.

## 7. Line count (official counter)

`python3 sprint_count.py .` from the repository root:

```text
   282  srtmedic.py
   282  TOTAL of 300: inside the limit
        4 test file(s) not counted
```

`tests/` (tests and fixtures) is free per the Sprint rules. Only `srtmedic.py` is counted; every line is ≤ 120 characters.

## 8. Known limits

* `E006 TOO_FAST` is diagnosed but not rewritten: `fix` lowers CPS only indirectly, when it extends a too-short cue (E004) into free room.
* A cue whose next cue starts less than 830 ms after its own start cannot be extended; it stays short (`E004` remains). If two cues start within 84 ms of each other, the earlier one is dropped (logged as `removed (no time before next cue)`) because no valid slot exists.
* Words are never split, so a single token wider than `--width` (or text wider than two lines) still reports `E007` after `fix`.
* UTF-16 is auto-detected only with a BOM; for BOM-less UTF-16 pass `--encoding utf-16-le` (or `utf-16-be`).
* Defaults target adult Korean content; use `--cps` / `--width` for other languages and audiences. The tool is not a translator, does not align subtitles to audio, and does not parse HTML/SSA style tags — tags in text are counted as characters. WebVTT is read, not written (VTT in → SRT out).
* `fix` drops malformed blocks (blocks with no valid timing line) and empty cues; both are reported in the change log so nothing disappears silently.

## 9. AI use disclosure (rule R4)

`srtmedic` was written with the help of a coding AI assistant (Pickle, the author's own AI assistant app): I set the requirements, chose the thresholds and their sources (Netflix Korean Timed Text Style Guide), decided the diagnostic codes and the fix policy, reviewed every line, and ran the test suite and fuzzer. I can explain every line of the file — a Korean line-by-line walkthrough is in [`docs/EXPLAIN.ko.md`](docs/EXPLAIN.ko.md). No code was copied from other projects; everything in `srtmedic.py` was written for this submission during the build window. `sprint_count.py` is the official counter script provided by Code Olympics and is not my code (it is skipped by the counter itself).

## 10. Files

```text
srtmedic.py                      the whole tool (282 counted lines)
tests/test_srtmedic.py           89 spec-based tests + 500-run fuzzer
tests/fixtures/*.srt, *.vtt      sample subtitles used by tests (not counted)
docs/EXPLAIN.ko.md               Korean line-by-line explanation (for rule R4)
sprint_count.py                  official Code Olympics Sprint counter (not mine)
demo/srtmedic-demo.mp4           demo video, 81.5 s, 1920×1080 (not counted)
```

**Demo video (81.5 s, 1920×1080, real CLI output):** watch it at <https://drive.google.com/file/d/1nSZL1TehMIS2YY4gkEUcnJWaRLFCeLhZ/view> (Google Drive, opens in a browser without an account) or play/download `demo/srtmedic-demo.mp4` from this repository. Recorded from the commands in section 4 plus `shift` and `sprint_count.py`.
