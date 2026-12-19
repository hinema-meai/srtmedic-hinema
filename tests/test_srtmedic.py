"""Spec-based tests for srtmedic. Run: python3 -m unittest discover -s tests

Expected values are written from the specification (diagnostic codes, default
thresholds, fix rules, CLI contract), not captured from program output.
"""
import argparse
import contextlib
import io
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
SCRIPT = os.path.join(ROOT, "srtmedic.py")
sys.path.insert(0, ROOT)
import srtmedic as sm  # noqa: E402

GAP = 84  # ms: two frames at 24 fps, rounded up


def cues_of(*specs):
    """Build a cue list with sequential indices from (start, end, text) tuples."""
    out = []
    for i, (start, end, text) in enumerate(specs, 1):
        out.append(sm.Cue(i, start, end, text.split("\n")))
    return out


def codes(findings, pos="any"):
    """Diagnostic codes, optionally only for one 1-based cue position."""
    return [f.code for f in findings if pos == "any" or f.pos == pos]


def run_cli(*argv, cwd=None):
    """Run srtmedic.py as a real subprocess; return CompletedProcess (text mode)."""
    return subprocess.run([sys.executable, SCRIPT, *argv], cwd=cwd, capture_output=True, text=True)


class ParserTests(unittest.TestCase):
    def test_parse_basic_two_cues(self):
        cues, bad, vtt = sm.parse("1\n00:00:01,000 --> 00:00:02,500\nHello\n\n"
                                  "2\n00:00:03,000 --> 00:00:04,000\nWorld\n")
        self.assertEqual(bad, [])
        self.assertFalse(vtt)
        self.assertEqual([c.idx for c in cues], [1, 2])
        self.assertEqual((cues[0].start, cues[0].end), (1000, 2500))
        self.assertEqual((cues[1].start, cues[1].end), (3000, 4000))
        self.assertEqual(cues[0].lines, ["Hello"])
        self.assertEqual(cues[1].lines, ["World"])

    def test_parse_ignores_extra_blank_lines(self):
        cues, bad, _ = sm.parse("\n\n1\n00:00:01,000 --> 00:00:02,000\nA\n\n\n\n2\n00:00:03,000 --> 00:00:04,000\nB\n\n\n")
        self.assertEqual([c.idx for c in cues], [1, 2])
        self.assertEqual(bad, [])

    def test_parse_missing_index_is_none(self):
        cues, _, _ = sm.parse("00:00:01,000 --> 00:00:02,000\nHi\n")
        self.assertEqual(len(cues), 1)
        self.assertIsNone(cues[0].idx)

    def test_parse_non_numeric_index_is_none(self):
        cues, bad, _ = sm.parse("intro\n00:00:01,000 --> 00:00:02,000\nHi\n")
        self.assertEqual(bad, [])
        self.assertEqual(len(cues), 1)
        self.assertIsNone(cues[0].idx)
        self.assertEqual(cues[0].lines, ["Hi"])

    def test_parse_arrow_without_spaces(self):
        cues, bad, _ = sm.parse("1\n00:00:01,000-->00:00:02,000\nHi\n")
        self.assertEqual(bad, [])
        self.assertEqual((cues[0].start, cues[0].end), (1000, 2000))

    def test_parse_srt_position_coordinates_after_timing(self):
        cues, bad, _ = sm.parse("1\n00:00:01,000 --> 00:00:02,000 X1:40 X2:600 Y1:20 Y2:50\nHi\n")
        self.assertEqual(bad, [])
        self.assertEqual((cues[0].start, cues[0].end), (1000, 2000))
        self.assertEqual(cues[0].lines, ["Hi"])

    def test_parse_dot_separator_and_short_fraction(self):
        cues, bad, _ = sm.parse("1\n00:00:01.5 --> 00:00:02.05\nHi\n")
        self.assertEqual(bad, [])
        self.assertEqual((cues[0].start, cues[0].end), (1500, 2050))

    def test_parse_webvtt_timestamps_without_hours(self):
        cues, bad, _ = sm.parse("1\n00:01.000 --> 00:02.500\nHi\n")
        self.assertEqual(bad, [])
        self.assertEqual((cues[0].start, cues[0].end), (1000, 2500))

    def test_parse_99_hours_round_trip(self):
        cues, bad, _ = sm.parse("1\n99:59:59,999 --> 99:59:59,999\nx\n")
        self.assertEqual(bad, [])
        self.assertEqual(cues[0].start, 359999999)
        self.assertEqual(sm.fmt_time(cues[0].start), "99:59:59,999")

    def test_parse_bad_block_is_collected_not_dropped(self):
        cues, bad, _ = sm.parse("stray text without timing\n\n1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        self.assertEqual(bad, [1])
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].lines, ["Hi"])

    def test_parse_malformed_timing_line_is_bad_block(self):
        cues, bad, _ = sm.parse("1\n00:00:01 --> 00:00:02,000\nHi\n")
        self.assertEqual(cues, [])
        self.assertEqual(bad, [1])

    def test_parse_crlf_and_bom_text(self):
        cues, bad, _ = sm.parse("\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\nHi\r\n")
        self.assertEqual(bad, [])
        self.assertEqual([(c.idx, c.start, c.end, c.lines) for c in cues], [(1, 1000, 2000, ["Hi"])])

    def test_parse_webvtt_header_note_and_settings(self):
        cues, bad, vtt, _, _ = sm.load(os.path.join(FIXTURES, "sample.vtt"))
        self.assertTrue(vtt)
        self.assertEqual(bad, [])
        self.assertEqual(len(cues), 2)
        self.assertEqual((cues[0].start, cues[0].end, cues[0].lines), (1000, 3000, ["안녕하세요"]))
        self.assertEqual((cues[1].start, cues[1].end, cues[1].lines), (4000, 6000, ["두 번째 자막입니다"]))

    def test_parse_text_lines_are_stripped(self):
        cues, _, _ = sm.parse("1\n00:00:01,000 --> 00:00:02,000\n  Hello  \n\tWorld\t\n")
        self.assertEqual(cues[0].lines, ["Hello", "World"])

    def test_parse_cue_without_text_has_no_lines(self):
        cues, bad, _ = sm.parse("1\n00:00:01,000 --> 00:00:02,000\n\n2\n00:00:03,000 --> 00:00:04,000\nB\n")
        self.assertEqual(bad, [])
        self.assertEqual(cues[0].lines, [])
        self.assertEqual(cues[1].lines, ["B"])


class DecodeTests(unittest.TestCase):
    def test_decode_utf8_clean_has_no_warning(self):
        text, enc, warns = sm.decode("1\nHi\n".encode("utf-8"))
        self.assertEqual((text, enc, warns), ("1\nHi\n", "utf-8", []))

    def test_decode_utf8_bom_warns_w002(self):
        text, enc, warns = sm.decode(b"\xef\xbb\xbf" + "1\nHi\n".encode("utf-8"))
        self.assertEqual(enc, "utf-8-sig")
        self.assertTrue(text.startswith("1\n"))
        self.assertEqual([w[0] for w in warns], ["W002"])

    def test_decode_utf16_with_bom_warns_w001(self):
        text, enc, warns = sm.decode("한글\n".encode("utf-16"))
        self.assertEqual((text, enc), ("한글\n", "utf-16"))
        self.assertEqual([w[0] for w in warns], ["W001"])

    def test_decode_cp949_warns_w001(self):
        text, enc, warns = sm.decode("한글 자막".encode("cp949"))
        self.assertEqual((text, enc), ("한글 자막", "cp949"))
        self.assertEqual([w[0] for w in warns], ["W001"])

    def test_decode_undecodable_bytes_fall_back_to_latin1(self):
        text, enc, warns = sm.decode(b"\xff\xff")
        self.assertEqual(enc, "latin-1")
        self.assertEqual([w[0] for w in warns], ["W001"])

    def test_decode_forced_encoding_skips_detection(self):
        text, enc, warns = sm.decode("한글".encode("cp949"), "cp949")
        self.assertEqual((text, enc, warns), ("한글", "cp949", []))

    def test_decode_unknown_encoding_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            sm.decode(b"x", "no-such-codec")

    def test_load_crlf_file_warns_w003(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.srt")
            with open(path, "wb") as fh:
                fh.write(b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHi\r\n")
            cues, bad, vtt, enc, warns = sm.load(path)
        self.assertEqual(len(cues), 1)
        self.assertEqual([w[0] for w in warns], ["W003"])

    def test_load_empty_file_yields_no_cues_e013(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.srt")
            Path(path).write_bytes(b"")
            cues, bad, vtt, enc, warns = sm.load(path)
        self.assertEqual((cues, bad, warns), ([], [], []))
        self.assertEqual(codes(sm.lint(cues, bad)), ["E013"])


class HelperTests(unittest.TestCase):
    def test_weight_mixed_text(self):
        self.assertEqual(sm.weight("한글"), 2.0)
        self.assertEqual(sm.weight("ab"), 1.0)
        self.assertEqual(sm.weight(" "), 0.5)
        self.assertEqual(sm.weight("!"), 0.5)
        self.assertEqual(sm.weight("한a"), 1.5)
        self.assertEqual(sm.weight("。！"), 2.0)  # CJK / fullwidth punctuation

    def test_fmt_time_including_over_99_hours_and_negative(self):
        self.assertEqual(sm.fmt_time(0), "00:00:00,000")
        self.assertEqual(sm.fmt_time(3723004), "01:02:03,004")
        self.assertEqual(sm.fmt_time(359999999), "99:59:59,999")
        self.assertEqual(sm.fmt_time(360000000), "100:00:00,000")
        self.assertEqual(sm.fmt_time(-1500), "-00:00:01,500")

    def test_ms_time_group_conversion(self):
        self.assertEqual(sm.ms("1", "02", "03", "4"), 3723400)
        self.assertEqual(sm.ms(None, "02", "03", "4"), 123400)
        self.assertEqual(sm.ms("99", "59", "59", "999"), 359999999)


class LintRuleTests(unittest.TestCase):
    def test_clean_fixture_has_no_findings(self):
        cues, bad, vtt, enc, warns = sm.load(os.path.join(FIXTURES, "clean.srt"))
        self.assertEqual(sm.lint(cues, bad, vtt), [])
        self.assertEqual(warns, [])

    def test_e001_unsorted_only(self):
        findings = sm.lint(cues_of((1000, 2000, "가나다"), (500, 1500, "가나다")))
        self.assertEqual(codes(findings), ["E001"])
        self.assertEqual(findings[0].pos, 2)

    def test_e002_overlap(self):
        findings = sm.lint(cues_of((1000, 2000, "가나다"), (1500, 2500, "가나다")))
        self.assertEqual(codes(findings), ["E002"])
        self.assertIn("0.50", findings[0].detail)

    def test_e009_gap_boundary_84_ok_83_flagged(self):
        ok = sm.lint(cues_of((1000, 2000, "가"), (2084, 3000, "가")))
        bad = sm.lint(cues_of((1000, 2000, "가"), (2083, 3000, "가")))
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad, 2), ["E009"])

    def test_e003_no_duration_zero_and_negative(self):
        zero = sm.lint(cues_of((1000, 1000, "가나다")))
        negative = sm.lint(cues_of((2000, 1000, "가나다")))
        self.assertEqual(codes(zero), ["E003"])
        self.assertEqual(codes(negative), ["E003"])

    def test_e004_boundary_830_ok_829_flagged(self):
        ok = sm.lint(cues_of((1000, 1830, "가")))
        bad = sm.lint(cues_of((1000, 1829, "가")))
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E004"])

    def test_e005_boundary_7000_ok_7001_flagged(self):
        ok = sm.lint(cues_of((0, 7000, "가")))
        bad = sm.lint(cues_of((0, 7001, "가")))
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E005"])

    def test_e006_boundary_12_cps_ok_13_flagged(self):
        ok = sm.lint(cues_of((0, 1000, "가" * 12)))
        bad = sm.lint(cues_of((0, 1000, "가" * 13)))
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E006"])

    def test_e006_latin_counts_half(self):
        ok = sm.lint(cues_of((0, 1000, "a" * 24)))   # 24 * 0.5 = 12.0 CPS
        bad = sm.lint(cues_of((0, 1000, "a" * 25)))  # 12.5 CPS
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E006"])

    def test_e006_cps_threshold_override(self):
        cues = cues_of((0, 1000, "가" * 11))
        self.assertEqual(codes(sm.lint(cues)), [])
        self.assertEqual(codes(sm.lint(cues, cps=10.0)), ["E006"])
        self.assertEqual(codes(sm.lint(cues, cps=20.0)), [])

    def test_e007_boundary_16_ok_16_5_flagged(self):
        ok = sm.lint(cues_of((0, 2000, "a" * 32)))   # 16.0
        bad = sm.lint(cues_of((0, 2000, "a" * 33)))  # 16.5
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E007"])

    def test_e007_width_threshold_override(self):
        cues = cues_of((0, 2000, "가" * 9))
        self.assertEqual(codes(sm.lint(cues)), [])
        self.assertEqual(codes(sm.lint(cues, width=8.0)), ["E007"])
        self.assertEqual(codes(sm.lint(cues, width=10.0)), [])

    def test_e008_two_lines_ok_three_flagged(self):
        ok = sm.lint(cues_of((0, 2000, "가\n나")))
        bad = sm.lint(cues_of((0, 2000, "가\n나\n다")))
        self.assertEqual(codes(ok), [])
        self.assertEqual(codes(bad), ["E008"])

    def test_e010_empty_or_whitespace_cue(self):
        empty = sm.lint([sm.Cue(1, 1000, 1000, [])])
        blank = sm.lint([sm.Cue(1, 0, 1000, ["   ", "\t"])])
        self.assertEqual(codes(empty), ["E010"])
        self.assertEqual(codes(blank), ["E010"])

    def test_e011_index_mismatch_missing_and_vtt_exemption(self):
        wrong = sm.lint([sm.Cue(2, 0, 1000, ["가"])])
        missing = sm.lint([sm.Cue(None, 0, 1000, ["가"])])
        good = sm.lint([sm.Cue(1, 0, 1000, ["가"])])
        vtt = sm.lint([sm.Cue(None, 0, 1000, ["가"])], vtt=True)
        self.assertEqual(codes(wrong), ["E011"])
        self.assertEqual(codes(missing), ["E011"])
        self.assertEqual(codes(good), [])
        self.assertEqual(codes(vtt), [])

    def test_e012_bad_blocks_and_e013_no_cues(self):
        both = sm.lint([], [10])
        self.assertEqual(codes(both), ["E012", "E013"])
        self.assertTrue(all(f.pos is None for f in both))
        self.assertEqual(codes(sm.lint([], [])), ["E013"])

    def test_unsorted_cue_does_not_double_report_overlap(self):
        findings = sm.lint(cues_of((1000, 3000, "가"), (500, 1500, "나")))
        self.assertEqual(codes(findings, 2), ["E001"])

    def test_stats_reports_worst_cps_widest_line_most_lines(self):
        cues = cues_of((0, 1000, "가나다나"), (3000, 4000, "가나다\n라마바라마바라마바라마바"))
        # cue 2: 3 + 12 = 15 hangul in 1.0 s -> 15.0 CPS, widest line 12.0, 2 lines
        self.assertEqual(sm.stats(cues), (15.0, 12.0, 2))


class WrapTests(unittest.TestCase):
    def test_wrap_keeps_short_text_on_one_line(self):
        self.assertEqual(sm.wrap("안녕하세요", 16), ["안녕하세요"])
        self.assertEqual(sm.wrap("안녕하세요 반갑습니다", 16), ["안녕하세요 반갑습니다"])  # 10.5 wide

    def test_wrap_balances_korean_into_two_lines(self):
        self.assertEqual(sm.wrap("안녕하세요 반갑습니다", 8), ["안녕하세요", "반갑습니다"])

    def test_wrap_never_splits_a_word(self):
        word = "가나다라마바사아자차카타파하"
        self.assertEqual(sm.wrap(word, 10), [word])

    def test_wrap_six_korean_words_balanced(self):
        self.assertEqual(sm.wrap("오늘은 정말 날씨가 좋아서 산책을 갑니다", 16),
                         ["오늘은 정말 날씨가", "좋아서 산책을 갑니다"])

    def test_wrap_english_line(self):
        self.assertEqual(sm.wrap("Hello world this line is too wide", 16),
                         ["Hello world this", "line is too wide"])

    def test_wrap_collapses_extra_spaces(self):
        self.assertEqual(sm.wrap("  hello   world  ", 16), ["hello world"])

    def test_wrap_infeasible_keeps_words_whole(self):
        self.assertEqual(sm.wrap("aaaaaaaaaaaaaaaaaaaa bb", 8), ["aaaaaaaaaaaaaaaaaaaa", "bb"])

    def test_wrap_empty_text(self):
        self.assertEqual(sm.wrap("   ", 16), [])


class FixTests(unittest.TestCase):
    def test_fix_sorts_and_renumbers(self):
        cues = [sm.Cue(2, 5000, 6000, ["나"]), sm.Cue(3, 0, 2000, ["가"])]
        out, logs = sm.fix_cues(cues)
        self.assertEqual([(c.idx, c.start, c.end) for c in out], [(1, 0, 2000), (2, 5000, 6000)])
        self.assertTrue(any("sorted" in line for line in logs))
        self.assertTrue(any("renumbered 3 -> 1" in line for line in logs))

    def test_fix_trims_overlap_to_two_frame_gap(self):
        out, logs = sm.fix_cues(cues_of((0, 2000, "가"), (1500, 3000, "나")))
        self.assertEqual(out[0].end, 1500 - GAP)  # 1416
        self.assertEqual(out[1].start, 1500)
        self.assertTrue(any("trimmed end" in line for line in logs))

    def test_fix_extends_short_cue_within_room(self):
        out, logs = sm.fix_cues(cues_of((1000, 1400, "가")))
        self.assertEqual(out[0].end, 1830)
        self.assertTrue(any("extended end" in line for line in logs))

    def test_fix_extension_is_limited_by_next_cue(self):
        out, _ = sm.fix_cues(cues_of((1000, 1400, "가"), (1700, 3000, "나")))
        self.assertEqual(out[0].end, 1700 - GAP)  # 1616: no room for 830 ms
        self.assertEqual(codes(sm.lint(out), 1), ["E004"])

    def test_fix_cuts_overlong_cue_to_7000_ms(self):
        out, logs = sm.fix_cues(cues_of((5000, 14000, "가")))
        self.assertEqual((out[0].start, out[0].end), (5000, 12000))
        self.assertTrue(any("cut end" in line for line in logs))

    def test_fix_repairs_zero_and_negative_duration(self):
        zero, _ = sm.fix_cues(cues_of((5000, 5000, "가")))
        negative, _ = sm.fix_cues(cues_of((5000, 4000, "가")))
        self.assertEqual((zero[0].start, zero[0].end), (5000, 5830))
        self.assertEqual((negative[0].start, negative[0].end), (5000, 5830))

    def test_fix_removes_empty_cues_and_bad_blocks(self):
        cues = [sm.Cue(1, 0, 2000, ["가"]), sm.Cue(2, 3000, 4000, [])]
        out, logs = sm.fix_cues(cues, bad=[12])
        self.assertEqual(len(out), 1)
        self.assertTrue(any("dropped malformed block" in line and "12" in line for line in logs))
        self.assertTrue(any("removed empty cue" in line for line in logs))

    def test_fix_opens_small_gap_to_84_ms(self):
        out, logs = sm.fix_cues(cues_of((0, 2000, "가"), (2050, 3000, "나")))
        self.assertEqual(out[0].end, 2050 - GAP)  # 1966
        self.assertEqual(codes(sm.lint(out)), [])
        self.assertTrue(any("trimmed end" in line for line in logs))

    def test_fix_drops_cue_with_no_time_slot(self):
        cues = [sm.Cue(1, 1000, 1000, ["가"]), sm.Cue(2, 1050, 2000, ["나"])]
        out, logs = sm.fix_cues(cues)
        self.assertEqual([(c.start, c.end) for c in out], [(1050, 2000)])
        self.assertTrue(any("removed (no time before next cue)" in line for line in logs))

    def test_fix_rewraps_wide_korean_line(self):
        out, logs = sm.fix_cues(cues_of((0, 4000, "오늘은 정말 날씨가 좋아서 산책을 갑니다")))
        self.assertEqual(out[0].lines, ["오늘은 정말 날씨가", "좋아서 산책을 갑니다"])
        self.assertTrue(any("re-wrapped 1 -> 2" in line for line in logs))

    def test_fix_rewraps_three_lines_to_one(self):
        out, logs = sm.fix_cues(cues_of((0, 3000, "세 줄\n짜리\n자막입니다")))
        self.assertEqual(out[0].lines, ["세 줄 짜리 자막입니다"])
        self.assertTrue(any("re-wrapped 3 -> 1" in line for line in logs))

    def test_fix_leaves_compliant_two_line_cue_alone(self):
        out, logs = sm.fix_cues(cues_of((0, 3000, "짧고 굵게\n한 줄 더")))
        self.assertEqual(out[0].lines, ["짧고 굵게", "한 줄 더"])
        self.assertEqual(logs, [])

    def test_fix_is_idempotent(self):
        cues, bad, vtt, _, _ = sm.load(os.path.join(FIXTURES, "demo_broken.srt"))
        first, logs1 = sm.fix_cues(cues, bad, vtt=vtt)
        second, logs2 = sm.fix_cues(first, [], vtt=vtt)
        self.assertTrue(logs1)
        self.assertEqual(logs2, [])
        self.assertEqual(sm.render(first), sm.render(second))

    def test_fix_does_not_mutate_input_cues(self):
        cues = cues_of((0, 2000, "가"), (1500, 3000, "나"))
        sm.fix_cues(cues)
        self.assertEqual([(c.start, c.end) for c in cues], [(0, 2000), (1500, 3000)])

    def test_fix_demo_fixture_reaches_zero_errors(self):
        cues, bad, vtt, _, _ = sm.load(os.path.join(FIXTURES, "demo_broken.srt"))
        self.assertGreater(len(sm.lint(cues, bad, vtt)), 10)
        out, logs = sm.fix_cues(cues, bad, vtt=vtt)
        self.assertEqual(sm.lint(out), [])
        self.assertEqual(len(out), 10)
        self.assertTrue(logs)

    def test_fix_cannot_break_an_unbreakable_word(self):
        out, logs = sm.fix_cues(cues_of((0, 4000, "가" * 20)))
        self.assertEqual(out[0].lines, ["가" * 20])
        self.assertEqual(codes(sm.lint(out)), ["E007"])

    def test_fix_on_webvtt_sets_sequential_srt_indices(self):
        cues, bad, vtt, _, _ = sm.load(os.path.join(FIXTURES, "sample.vtt"))
        out, logs = sm.fix_cues(cues, bad, vtt=vtt)
        self.assertEqual([c.idx for c in out], [1, 2])
        self.assertFalse(any("renumbered" in line for line in logs))
        self.assertTrue(sm.render(out).startswith("1\n00:00:01,000 --> 00:00:03,000\n"))


class ShiftTests(unittest.TestCase):
    def test_shift_positive_and_negative(self):
        cues = cues_of((1000, 2000, "가"), (3000, 4000, "나"))
        later, logs = sm.shift_cues(cues, 500)
        earlier, _ = sm.shift_cues(cues, -500)
        self.assertEqual([(c.start, c.end) for c in later], [(1500, 2500), (3500, 4500)])
        self.assertEqual([(c.start, c.end) for c in earlier], [(500, 1500), (2500, 3500)])
        self.assertEqual(logs, [])

    def test_shift_clamps_start_below_zero(self):
        out, logs = sm.shift_cues(cues_of((500, 1200, "가")), -700)
        self.assertEqual((out[0].start, out[0].end), (0, 500))
        self.assertTrue(any("clamped" in line for line in logs))

    def test_shift_drops_cue_ending_at_or_before_zero(self):
        out, logs = sm.shift_cues(cues_of((500, 1000, "가"), (2000, 3000, "나")), -1000)
        self.assertEqual([(c.start, c.end, c.lines) for c in out], [(1000, 2000, ["나"])])
        self.assertTrue(any("removed (would end at 00:00:00,000)" in line for line in logs))
        self.assertTrue(any("kept, renumbered 1..1" in line for line in logs))

    def test_parse_seconds_formats(self):
        self.assertEqual(sm.parse_seconds("-0.5"), -500)
        self.assertEqual(sm.parse_seconds("+1.25"), 1250)
        self.assertEqual(sm.parse_seconds("2"), 2000)
        with self.assertRaises(argparse.ArgumentTypeError):
            sm.parse_seconds("fast")


class RenderAndNamingTests(unittest.TestCase):
    def test_render_round_trip_is_lf_only(self):
        text = "1\n00:00:01,000 --> 00:00:02,500\n가나다\n라마바\n\n2\n00:00:03,000 --> 00:00:04,000\n끝\n"
        out = sm.render(sm.parse(text)[0])
        self.assertEqual(out, text)
        self.assertNotIn("\r", out)

    def test_default_out_names(self):
        self.assertEqual(sm.default_out("a/b.srt", "fixed"), "a/b.fixed.srt")
        self.assertEqual(sm.default_out("a/b.vtt", "shifted"), "a/b.shifted.srt")
        self.assertEqual(sm.default_out("a/b", "fixed"), "a/b.fixed.srt")
        self.assertEqual(sm.default_out("a/b.txt", "fixed"), "a/b.txt.fixed.srt")


class CliTests(unittest.TestCase):
    def test_cli_check_exit_codes_0_1_2(self):
        clean = os.path.join(FIXTURES, "clean.srt")
        broken = os.path.join(FIXTURES, "demo_broken.srt")
        self.assertEqual(run_cli("check", clean).returncode, 0)
        self.assertEqual(run_cli("check", broken).returncode, 1)
        missing = run_cli("check", os.path.join(FIXTURES, "no-such-file.srt"))
        self.assertEqual(missing.returncode, 2)
        self.assertIn("srtmedic:", missing.stderr)

    def test_cli_check_report_has_findings_legend_and_summary(self):
        res = run_cli("check", os.path.join(FIXTURES, "demo_broken.srt"))
        self.assertIn("E012 BAD_BLOCK", res.stdout)
        self.assertIn("E009 GAP_TOO_SMALL", res.stdout)
        self.assertIn("Legend", res.stdout)
        self.assertIn("FAIL: 24 error(s)", res.stdout)
        self.assertIn("worst CPS", res.stdout)
        self.assertIn("widest line", res.stdout)

    def test_cli_check_multiple_files_totals(self):
        res = run_cli("check", os.path.join(FIXTURES, "clean.srt"), os.path.join(FIXTURES, "demo_broken.srt"))
        self.assertEqual(res.returncode, 1)
        self.assertIn("2 file(s), 24 error(s) total", res.stdout)

    def test_cli_check_threshold_flags(self):
        clean = os.path.join(FIXTURES, "clean.srt")
        self.assertEqual(run_cli("check", clean, "--cps", "5").returncode, 1)
        self.assertEqual(run_cli("check", clean, "--cps", "12").returncode, 0)
        self.assertEqual(run_cli("check", clean, "--width", "8").returncode, 1)
        self.assertEqual(run_cli("check", clean, "--width", "16").returncode, 0)

    def test_cli_fix_default_output_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(FIXTURES, "demo_broken.srt")
            original = Path(src).read_bytes()
            path = os.path.join(tmp, "demo.srt")
            with open(path, "wb") as fh:
                fh.write(original)
            res = run_cli("fix", path)
            self.assertEqual(res.returncode, 0)
            self.assertIn("Check after fix: 0 errors.", res.stdout)
            self.assertIn("demo.srt -> ", res.stdout)
            self.assertEqual(Path(path).read_bytes(), original)
            out = os.path.join(tmp, "demo.fixed.srt")
            data = Path(out).read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r", data)
            text = data.decode("utf-8")
            self.assertIn("1\n00:00:00,300 --> 00:00:02,016\n", text)
            self.assertIn("오늘은 정말 날씨가\n좋아서 산책을 갑니다\n", text)
            self.assertIn("10\n00:00:26,500 --> 00:00:27,330\n", text)

    def test_cli_fix_with_output_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "in.srt")
            dest = os.path.join(tmp, "sub", "out.srt")
            os.makedirs(os.path.dirname(dest))
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("1\n00:00:01,000 --> 00:00:01,500\n가\n")
            res = run_cli("fix", path, "-o", dest)
            self.assertEqual(res.returncode, 0)
            self.assertTrue(os.path.exists(dest))
            self.assertIn("00:00:01,000 --> 00:00:01,830", Path(dest).read_text(encoding="utf-8"))

    def test_cli_fix_exits_1_when_errors_remain(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "word.srt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("1\n00:00:01,000 --> 00:00:05,000\n" + "가" * 20 + "\n")
            res = run_cli("fix", path)
            self.assertEqual(res.returncode, 1)
            self.assertIn("1 error(s) remain:", res.stdout)
            self.assertIn("E007", res.stdout)

    def test_cli_shift_accepts_negative_seconds_positional(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "demo.srt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("1\n00:00:00,300 --> 00:00:02,300\n가\n\n2\n00:00:03,000 --> 00:00:04,000\n나\n")
            res = run_cli("shift", path, "-0.5")
            self.assertEqual(res.returncode, 0)
            self.assertIn("shift -500 ms", res.stdout)
            self.assertIn("clamped", res.stdout)
            out = Path(tmp, "demo.shifted.srt").read_text(encoding="utf-8")
            self.assertIn("1\n00:00:00,000 --> 00:00:01,800\n", out)
            self.assertIn("2\n00:00:02,500 --> 00:00:03,500\n", out)

    def test_cli_version_and_no_args(self):
        res = run_cli("--version")
        self.assertEqual(res.returncode, 0)
        self.assertIn("srtmedic 1.0.0", res.stdout)
        self.assertEqual(run_cli().returncode, 2)

    def test_cli_unknown_encoding_exits_2(self):
        res = run_cli("check", os.path.join(FIXTURES, "clean.srt"), "--encoding", "nope")
        self.assertEqual(res.returncode, 2)
        self.assertIn("srtmedic:", res.stderr)

    def test_cli_webvtt_autodetect_and_forced_flag(self):
        vtt = os.path.join(FIXTURES, "sample.vtt")
        res = run_cli("check", vtt)
        self.assertEqual(res.returncode, 0)
        self.assertIn("WebVTT", res.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            renamed = os.path.join(tmp, "sample.txt")
            with open(renamed, "wb") as fh:
                fh.write(b"1\n00:00:01.000 --> 00:00:03.000\n\xec\x95\x88\xeb\x85\x95\n")
            res = run_cli("check", renamed, "--vtt")
            self.assertEqual(res.returncode, 0)
            self.assertIn("WebVTT", res.stdout)

    def test_cli_cp949_file_is_flagged_as_warning_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cp949.srt")
            with open(path, "wb") as fh:
                fh.write("1\n00:00:01,000 --> 00:00:02,000\n한글 자막\n".encode("cp949"))
            res = run_cli("check", path)
            self.assertEqual(res.returncode, 0)
            self.assertIn("W001 LEGACY_ENCODING", res.stdout)
            self.assertIn("decoded as cp949", res.stdout)
            res = run_cli("fix", path)
            self.assertEqual(res.returncode, 0)
            text = Path(tmp, "cp949.fixed.srt").read_text(encoding="utf-8")
            self.assertIn("한글 자막", text)


class FuzzTests(unittest.TestCase):
    JUNK = [b"1", b"2", b"-->", b"00:00:01,000", b"00:00:02,000", b"WEBVTT", b"NOTE", b"STYLE",
            b"\xea\xb0\x80", b"\xff\xfe", b"\xef\xbb\xbf", b"\r\n", b"\r", b"\n\n", b"00:99:99.999",
            b"99999999999999999999", b":", b",", b".", b"X1:1", b"\x00", b"align:start"]

    def _junk(self, rng):
        return b"".join(rng.choice(self.JUNK + [b"\n"]) for _ in range(rng.randrange(1, 40)))

    def test_random_bytes_500_runs_never_crash(self):
        rng = random.Random(20261220)
        out_buf, err_buf = io.StringIO(), io.StringIO()
        checked = 0
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "fuzz.srt")
            for n in range(500):
                if n % 5 == 0:
                    data = self._junk(rng)
                else:
                    size = rng.choice([0, 1, 2, 3, 7, 32, 128, 512, 2048])
                    data = bytes(rng.randrange(256) for _ in range(size))
                with open(path, "wb") as fh:
                    fh.write(data)
                dests = [path + ".fixed.srt", path + ".shifted.srt"]
                for argv in (["check", path], ["fix", path, "-o", dests[0]],
                             ["shift", path, str(round(rng.uniform(-3, 3), 3)), "-o", dests[1]]):
                    out_buf.seek(0); out_buf.truncate()
                    err_buf.seek(0); err_buf.truncate()
                    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                        try:
                            rc = sm.main(argv)
                        except SystemExit as exc:
                            rc = exc.code if isinstance(exc.code, int) else 1
                    self.assertIn(rc, (0, 1, 2), msg=f"argv={argv} data={data[:40]!r}")
                    self.assertNotIn("internal error", err_buf.getvalue())
                    self.assertNotIn("Traceback", err_buf.getvalue())
                    self.assertNotIn("Traceback", out_buf.getvalue())
                    if argv[0] in ("fix", "shift") and os.path.exists(argv[-1]):
                        Path(argv[-1]).read_bytes().decode("utf-8")  # output must be valid UTF-8
                    checked += 1
        self.assertEqual(checked, 1500)


if __name__ == "__main__":
    unittest.main()
