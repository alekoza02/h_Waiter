"""
Run with:  python -m unittest discover -s tests -v   (no extra dependencies)
"""
import contextlib
import io
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screen import FakeScreen  # noqa: E402
import waiter as waiter_module  # noqa: E402
from waiter import CMDApi, MathUtils, RemoteWaiter, ThreadManager, Waiter, _BarState, _tracked, get_worker, init_worker  # noqa: E402


@contextlib.contextmanager
def waiter_output(**kwargs):
    """A Waiter that writes plain lines to a captured stdout; yields (waiter, read_output)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        kwargs.setdefault("interactive", False)
        w = Waiter(**kwargs)
        try:
            yield w, out.getvalue
        finally:
            w.close()



@contextlib.contextmanager
def screen_waiter(width=80, height=24, **kwargs):
    """An interactive (animated) Waiter whose output is replayed through a fake terminal: yields (waiter, screen)."""
    out = io.StringIO()
    with mock.patch.dict(os.environ, {"COLUMNS": str(width), "LINES": str(height)}):
        os.environ.pop("NO_COLOR", None)
        os.environ.pop("FORCE_COLOR", None)
        with contextlib.redirect_stdout(out):
            kwargs.setdefault("interactive", True)
            w = Waiter(**kwargs)
            try:
                yield w, lambda: FakeScreen(width, height).feed(out.getvalue())
            finally:
                w.close()


def wait_for(condition, timeout=3.0):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


class TruncateFastTests(unittest.TestCase):
    def test_short_text_is_untouched(self):
        self.assertEqual(CMDApi.truncate_fast("hello", 10), "hello")

    def test_plain_text_is_cut_at_width(self):
        self.assertEqual(CMDApi.truncate_fast("hello world", 5), "hello")

    def test_ansi_codes_do_not_count_as_visible_width(self):
        red = "\033[31m"
        # 5 visible chars after the code: the code itself must be kept and not eat into the width.
        self.assertEqual(CMDApi.truncate_fast(f"{red}hello world", 5), f"{red}hello")

    def test_ansi_only_after_cut_is_dropped(self):
        self.assertEqual(CMDApi.truncate_fast("abc\033[0mdef", 3), "abc")


class ColorTests(unittest.TestCase):
    def test_endpoints(self):
        start, end = (0, 56, 209), (148, 177, 255)
        for got, want in ((MathUtils.interp_oklch(start, end, 0), start), (MathUtils.interp_oklch(start, end, 1), end)):
            for g, w in zip(got, want):
                self.assertAlmostEqual(g, w, delta=2)

    def test_t_is_clamped(self):
        a, b = (10, 20, 30), (200, 150, 100)
        self.assertEqual(MathUtils.interp_oklch(a, b, -5), MathUtils.interp_oklch(a, b, 0))
        self.assertEqual(MathUtils.interp_oklch(a, b, 5), MathUtils.interp_oklch(a, b, 1))

    def test_result_is_valid_rgb(self):
        for t in (0, 0.25, 0.5, 0.75, 1):
            self.assertTrue(all(0 <= c <= 255 for c in MathUtils.interp_oklch((255, 0, 0), (0, 0, 255), t)))


class IterateTests(unittest.TestCase):
    def test_yields_every_item_and_reports_completion(self):
        with waiter_output() as (w, read):
            self.assertEqual(list(w.iterate(range(5))), [0, 1, 2, 3, 4])
        self.assertIn("Completed!", read())
        self.assertIn("5 / 5", read())

    def test_int_and_float_are_ranges(self):
        with waiter_output() as (w, _):
            self.assertEqual(list(w.iterate(3)), [0, 1, 2])
            self.assertEqual(list(w.iterate(2.9)), [0, 1])

    def test_empty_iterable_does_not_crash(self):
        with waiter_output() as (w, read):
            self.assertEqual(list(w.iterate([])), [])
        self.assertIn("0 / 0", read())

    def test_generator_is_consumed_lazily_and_once(self):
        produced = []

        def gen():
            for i in range(4):
                produced.append(i)
                yield i

        with waiter_output() as (w, read):
            it = w.iterate(gen())
            next(it)
            self.assertEqual(produced, [0])  # nothing was read ahead to count the items
            list(it)
        self.assertEqual(produced, [0, 1, 2, 3])
        self.assertIn("Completed! 4", read())

    def test_eta_formatting(self):
        self.assertEqual(Waiter._format_duration(None), "--:--")
        self.assertEqual(Waiter._format_duration(75), "01:15")
        self.assertEqual(Waiter._format_duration(3725), "1:02:05")


class LoggingTests(unittest.TestCase):
    def test_levels_and_caller(self):
        with waiter_output() as (w, read):
            w.log("a")
            w.successfull("b")
            w.warning("c")
            w.error("d")
            w.custom_log("e")
        out = read()
        for tag in ("INFO", "SUCCESS", "WARNING", "ERROR", "CUSTOM"):
            self.assertIn(tag, out)
        self.assertIn("test_waiter.py", out)  # show_caller points at this file, not the library

    def test_min_level_filters_lower_levels(self):
        with waiter_output() as (w, read):
            w.set_min_level("warning")
            w.log("hidden-info")
            w.warning("shown-warning")
        self.assertNotIn("hidden-info", read())
        self.assertIn("shown-warning", read())

    def test_unknown_level_name_is_rejected(self):
        with waiter_output() as (w, _):
            with self.assertRaises(ValueError):
                w.set_min_level("loud")

    def test_log_file_is_plain_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "run.log")
            with waiter_output(log_file=path) as (w, _):
                w.error("to-file")
                list(w.iterate(3))
            with open(path, encoding="utf-8") as log:
                text = log.read()
        self.assertIn("to-file", text)
        self.assertIn("Completed!", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\r", text)

    def test_non_interactive_output_has_no_escape_codes(self):
        with waiter_output() as (w, read):
            w.warning("plain please")
            list(w.iterate(3))
        self.assertNotIn("\x1b", read())
        self.assertNotIn("\r", read().replace("\r\n", "\n"))


class TimerTests(unittest.TestCase):
    def test_with_block_returns_waiter_and_prints_result(self):
        with waiter_output() as (w, read):
            with w("my block") as handle:
                self.assertIs(handle, w)
        self.assertIn("my block", read())
        self.assertIn("Timer finished", read())

    def test_very_short_block_is_safe(self):
        with waiter_output() as (w, _):
            with w("instant"):
                pass
            self.assertGreaterEqual(w.elapsed, 0)

    def test_nested_timer_raises_clear_error_and_keeps_threads(self):
        with waiter_output() as (w, _):
            with w("outer"):
                with self.assertRaises(RuntimeError):
                    with w("inner"):
                        pass
            self.assertTrue(w.thread_manager.threads["prompt_flush"].is_alive())

    def test_timed_decorator(self):
        with waiter_output() as (w, read):
            @w.timed
            def add(a, b):
                "docstring"
                return a + b

            @w.timed("custom label")
            def noop():
                return "ok"

            self.assertEqual(add(1, 2), 3)
            self.assertEqual((add.__name__, add.__doc__), ("add", "docstring"))
            self.assertEqual(noop(), "ok")
        self.assertIn("add", read())
        self.assertIn("custom label", read())

    def test_timed_function_called_inside_a_timer_just_runs(self):
        with waiter_output() as (w, _):
            @w.timed
            def inner():
                return 7

            with w("outer"):
                self.assertEqual(inner(), 7)


class PrintCaptureTests(unittest.TestCase):
    def test_prints_go_through_the_formatter(self):
        real = sys.stdout
        with waiter_output(capture_prints=True) as (w, read):
            self.assertIsNot(sys.stdout, real)
            print("hello", "world", 42)
        out = read()
        self.assertIn("PRINT", out)
        self.assertIn("hello world 42", out)
        self.assertIn("test_waiter.py", out)  # the caller is the print() line, not the library

    def test_stdout_is_restored_on_close(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            before = sys.stdout
            w = Waiter(interactive=False, capture_prints=True)
            w.close()
            self.assertIs(sys.stdout, before)
            print("plain again")
        self.assertIn("plain again", out.getvalue())
        self.assertNotIn("PRINT", out.getvalue())

    def test_partial_lines_are_joined_and_flushed_on_close(self):
        with waiter_output(capture_prints=True) as (w, read):
            print("a", end="")
            print("b")
            print("no newline", end="")
        self.assertIn("ab", read())
        self.assertIn("no newline", read())

    def test_unterminated_line_keeps_the_caller_that_started_it(self):
        def starts_a_line():
            print("started here", end="")

        with waiter_output(capture_prints=True) as (w, read):
            starts_a_line()
            print(" and finished here")  # completes the line, but it was started by starts_a_line()
            starts_a_line()  # left unterminated: flushed by close()
        lines = [line for line in read().splitlines() if "started here" in line]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn("starts_a_line", line)
            self.assertNotIn("_finalize", line)
            self.assertIn("test_waiter.py", line)  # the user's file, not the library's

    def test_respects_min_level_and_log_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "run.log")
            with waiter_output(capture_prints=True, log_file=path) as (w, read):
                print("kept")
                w.set_min_level("warning")
                print("dropped")
            with open(path, encoding="utf-8") as log:
                text = log.read()
        self.assertIn("kept", text)
        self.assertNotIn("dropped", text)
        self.assertNotIn("dropped", read())

    def test_off_by_default(self):
        with waiter_output() as (w, _):
            before = sys.stdout
            self.assertIsNone(w._capture)
            self.assertIs(sys.stdout, before)


class FakeScreenTests(unittest.TestCase):
    def test_cursor_up_and_erase_to_end_of_screen(self):
        screen = FakeScreen(20, 5).feed("one\ntwo\nthree").feed("\r\x1b[2A\x1b[J").feed("new")
        self.assertEqual(screen.lines(), ["new"])

    def test_text_past_the_last_column_wraps(self):
        self.assertEqual(FakeScreen(5, 5).feed("abcdefgh").lines(), ["abcde", "fgh"])

    def test_cursor_up_stops_at_the_top_of_the_viewport(self):
        screen = FakeScreen(10, 3).feed("1\n2\n3\n4\n5\x1b[9A\x1b[J")
        self.assertEqual(screen.lines(), ["1", "2", "3"])  # rows 1-2 scrolled out of view and can't be reached

    def test_reset(self):
        self.assertEqual(FakeScreen().feed("junk\nmore\x1bcfresh").lines(), ["fresh"])


class BarStateTests(unittest.TestCase):
    def test_steady_speed_gives_exact_rate_and_eta(self):
        state = _BarState(100, 0.0)
        self.assertEqual(state.update(0, 0.0), (0.0, None))  # nothing to estimate from yet
        rate, eta = state.update(10, 1.0)
        self.assertAlmostEqual(rate, 10)
        self.assertAlmostEqual(eta, 9.0)

    def test_speed_is_smoothed_so_the_eta_does_not_jump(self):
        state = _BarState(1000, 0.0)
        state.update(10, 1.0)  # 10 it/s
        rate, _ = state.update(110, 2.0)  # a burst of 100 it/s
        self.assertAlmostEqual(rate, 0.3 * 100 + 0.7 * 10)
        self.assertLess(rate, 100)

    def test_unknown_total_has_no_eta(self):
        state = _BarState(None, 0.0)
        state.update(1, 1.0)
        self.assertIsNone(state.update(2, 2.0)[1])

    def test_slow_rates_keep_a_decimal(self):
        self.assertEqual(Waiter._format_rate(0.5), "0.5")
        self.assertEqual(Waiter._format_rate(12.4), "12")


class TrackedTests(unittest.TestCase):
    def run_tracked(self, iterable, **kwargs):
        calls = []
        items = list(_tracked(iterable, lambda *call: calls.append(call), 40, **kwargs))
        return items, calls

    def test_reports_updates_then_final(self):
        items, calls = self.run_tracked(range(3))
        self.assertEqual(items, [0, 1, 2])
        self.assertEqual([call[0] for call in calls], ["start", "update", "update", "update", "final"])
        self.assertEqual(calls[-1][1:3], (3, 3))

    def test_not_live_reports_only_the_start_and_the_final(self):
        _, calls = self.run_tracked(range(3), live=False)  # the start still matters: it is what "took" is measured from
        self.assertEqual([call[0] for call in calls], ["start", "final"])

    def test_closing_early_reports_abort(self):
        calls = []
        generator = _tracked(range(10), lambda *call: calls.append(call), 40)
        next(generator)
        generator.close()
        self.assertEqual(calls[-1][0], "abort")

    def test_an_exception_in_the_iterable_reports_abort(self):
        def broken():
            yield 1
            raise RuntimeError("boom")

        calls = []
        with self.assertRaises(RuntimeError):
            list(_tracked(broken(), lambda *call: calls.append(call), 40))
        self.assertEqual(calls[-1][0], "abort")

    def test_min_interval_throttles_updates_but_not_first_or_last(self):
        _, calls = self.run_tracked(range(1000), min_interval=60)
        self.assertEqual([call[0] for call in calls], ["start", "update", "update", "final"])  # first and last item only


class LiveRegionTests(unittest.TestCase):
    def test_nested_bars_each_get_a_line_and_only_the_outer_one_stays(self):
        with screen_waiter() as (w, screen):
            for _ in w.iterate(2, desc="outer"):
                for step in w.iterate(range(4), desc="inner"):
                    if step == 1:
                        wait_for(lambda: "inner" in screen().text())
                        for tick in range(3):  # every log line forces a redraw of the two-line region
                            w.log(f"tick {tick}")
                            wait_for(lambda: f"tick {tick}" in screen().text())
                        lines = screen().lines()
                        self.assertTrue(lines[-2].startswith("outer"))  # one line each, in creation order
                        self.assertTrue(lines[-1].startswith("inner"))
                        # redrawn in place: no stale copies of an earlier frame left behind
                        self.assertEqual([line[:5] for line in lines].count("outer"), 1)
                        self.assertEqual([line[:5] for line in lines].count("inner"), 1)
        final = screen().text()
        self.assertEqual(final.count("outer: Completed!"), 1)
        self.assertNotIn("inner", final)

    def test_leave_can_be_forced_either_way(self):
        with screen_waiter() as (w, screen):
            list(w.iterate(3, desc="kept"))  # outermost: kept by default
            list(w.iterate(3, desc="hidden", leave=False))
            for _ in w.iterate(1):
                list(w.iterate(3, desc="forced", leave=True))  # nested: hidden by default, but asked to stay
        text = screen().text()
        self.assertIn("kept: Completed!", text)
        self.assertNotIn("hidden", text)
        self.assertIn("forced: Completed!", text)

    def test_break_removes_the_bar(self):
        with screen_waiter() as (w, screen):
            for item in w.iterate(range(100), desc="stale"):
                if item == 5:
                    wait_for(lambda: "stale" in screen().text())
                    break
            wait_for(lambda: "stale" not in screen().text())

    def test_exception_in_the_loop_does_not_leave_a_stale_bar(self):
        with screen_waiter() as (w, screen):
            with self.assertRaises(RuntimeError):
                for item in w.iterate(range(100), desc="stale"):
                    wait_for(lambda: "stale" in screen().text())
                    raise RuntimeError("boom")
        self.assertNotIn("stale", screen().text())

    def test_log_lines_are_printed_above_the_live_bar(self):
        with screen_waiter(width=140) as (w, screen):  # wide: the caller tag of a long test name would cut the message
            for step in w.iterate(range(50), desc="bar"):
                if step == 2:
                    wait_for(lambda: "bar" in screen().text())
                    w.warning("something happened")
                    wait_for(lambda: "something happened" in screen().text())
                    lines = screen().lines()
                    self.assertIn("something happened", lines[-2])
                    self.assertTrue(lines[-1].startswith("bar"))
                    break

    def test_no_line_reaches_the_last_column_and_the_bar_shrinks_to_keep_the_numbers(self):
        with screen_waiter(width=72) as (w, screen):  # too narrow for the default 40-character bar plus the numbers
            w.warning("a message that is far longer than the terminal is wide " * 3)
            for step in w.iterate(range(100), desc="narrow"):
                if step == 50:
                    wait_for(lambda: "narrow" in screen().text())
                    bar_line = screen().lines()[-1]
                    self.assertIn("ETA", bar_line)  # not cut off
                    break
        self.assertTrue(all(len(line) <= 71 for line in screen().lines()))

    def test_resize_replays_the_history_and_the_live_region(self):
        with screen_waiter() as (w, screen):
            w.log("kept in history")
            w._put_live("demo", "LIVE-LINE")
            wait_for(lambda: "LIVE-LINE" in screen().text())
            before = screen().lines()
            w.cmd.FLAG_terminal_size_changed = True
            wait_for(lambda: not w.cmd.FLAG_terminal_size_changed)
            time.sleep(0.1)
            self.assertEqual(screen().lines(), before)

    def test_timer_is_a_live_line_that_becomes_a_permanent_one(self):
        with screen_waiter(width=130) as (w, screen):
            with w("my timer"):
                wait_for(lambda: "Timer started at" in screen().text())
            wait_for(lambda: "Timer finished at" in screen().text())
        self.assertNotIn("Timer started at", screen().text())

    def test_crash_while_a_bar_is_live_keeps_the_traceback_on_screen(self):
        script = (
            "import sys, time; sys.path.insert(0, %r)\n"
            "from waiter import Waiter\n"
            "w = Waiter(interactive=True, capture_prints=True)\n"
            "w.log('before')\n"
            "for i in w.iterate(50, desc='work'):\n"
            "    time.sleep(0.01)\n"
            "    if i == 20:\n"
            "        print('last words')\n"
            "        raise RuntimeError('TRACEBACK-MARKER')\n"
        ) % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, COLUMNS="90", LINES="24", PYTHONIOENCODING="utf-8")
        env.pop("NO_COLOR", None)
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, env=env, timeout=60)
        screen = FakeScreen(90, 24).feed(done.stdout.decode("utf-8")).feed(done.stderr.decode("utf-8").replace("\r\n", "\n"))
        text = screen.text()
        self.assertIn("TRACEBACK-MARKER", text)
        self.assertLess(text.index("last words"), text.index("Traceback"))  # pending output is flushed first
        self.assertNotIn("work:", text)  # and the bar is gone


class SpinnerTests(unittest.TestCase):
    def test_spinner_runs_then_leaves_a_result_line(self):
        with screen_waiter() as (w, screen):
            with w.spinner("Downloading") as spinner:
                wait_for(lambda: "Downloading" in screen().text())
                spinner.label = "Downloading (almost)"
                wait_for(lambda: "almost" in screen().text())
            wait_for(lambda: "⟶" in screen().text())
        text = screen().text()
        self.assertIn("✔ Downloading (almost) ⟶", text)
        self.assertEqual(text.count("Downloading"), 1)  # no leftover spinner frame

    def test_failing_block_is_marked(self):
        with screen_waiter() as (w, screen):
            with self.assertRaises(ValueError):
                with w.spinner("Risky"):
                    raise ValueError("no")
        self.assertIn("✘ Risky failed after", screen().text())

    def test_non_interactive_only_prints_the_result(self):
        with waiter_output() as (w, read):
            with w.spinner("Quiet"):
                pass
        self.assertIn("Quiet", read())
        self.assertNotIn("\x1b", read())

    def test_several_spinners_can_run_at_once(self):
        with screen_waiter() as (w, screen):
            with w.spinner("first"), w.spinner("second"):
                wait_for(lambda: "first" in screen().text() and "second" in screen().text())


class StatusLineTests(unittest.TestCase):
    def test_status_is_pinned_below_the_bars_and_replaced_in_place(self):
        with screen_waiter() as (w, screen):
            w.status(loss=0.231, lr=1e-3)
            wait_for(lambda: "loss=0.231  lr=0.001" in screen().text())
            for step in w.iterate(range(30), desc="bar"):  # created after the status: still drawn above it
                if step == 3:
                    wait_for(lambda: "bar" in screen().text())
                    lines = screen().lines()
                    self.assertTrue(lines[-2].startswith("bar"))
                    self.assertEqual(lines[-1], "loss=0.231  lr=0.001")
                    w.status("new text", step=7)
                    wait_for(lambda: "new text  step=7" in screen().text())
                    self.assertNotIn("loss=", screen().text())  # replaced, not stacked
                    self.assertEqual([line[:3] for line in screen().lines()].count("bar"), 1)
                    break

    def test_empty_status_removes_the_line(self):
        with screen_waiter() as (w, screen):
            w.status("hello")
            wait_for(lambda: "hello" in screen().text())
            w.status()
            wait_for(lambda: "hello" not in screen().text())

    def test_status_goes_away_when_the_waiter_closes(self):
        with screen_waiter() as (w, screen):
            w.log("kept")
            w.status("temporary")
            wait_for(lambda: "temporary" in screen().text())
        self.assertNotIn("temporary", screen().text())
        self.assertIn("kept", screen().text())

    def test_values_are_formatted(self):
        with screen_waiter() as (w, screen):
            w.status(a=1, b=0.123456789, c="x", d=1e-8)
            wait_for(lambda: "a=1" in screen().text())
            self.assertIn("a=1  b=0.1235  c=x  d=1e-08", screen().text())

    def test_status_is_not_shown_or_logged_when_not_animated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "run.log")
            with waiter_output(log_file=path) as (w, read):
                w.status("invisible", n=1)
                w.log("visible")
            with open(path, encoding="utf-8") as log:
                text = log.read()
        self.assertNotIn("invisible", read())
        self.assertNotIn("invisible", text)
        self.assertIn("visible", text)

    def test_status_survives_a_resize(self):
        with screen_waiter() as (w, screen):
            w.status("still here")
            wait_for(lambda: "still here" in screen().text())
            w.cmd.FLAG_terminal_size_changed = True
            wait_for(lambda: not w.cmd.FLAG_terminal_size_changed)
            time.sleep(0.1)
            self.assertIn("still here", screen().text())


class FinalLineTests(unittest.TestCase):
    def test_final_line_shows_total_time_and_average_speed(self):
        with waiter_output() as (w, read):
            list(w.iterate(5))
        self.assertIn("took", read())
        self.assertIn("avg", read())

    def average_speed(self, text):
        return float(re.search(r"avg ([\d.]+) it/s", text).group(1))

    def test_average_speed_is_measured_even_when_nothing_is_animated(self):
        with waiter_output() as (w, read):  # not animated: the bar only ever reports its start and its end
            for _ in w.iterate(6):
                time.sleep(0.05)
        self.assertTrue(5 < self.average_speed(read()) < 25, read())  # ~20 it/s, not the 0.0 of "no time elapsed"

    def test_average_speed_of_an_unsized_loop_is_measured_too(self):
        with waiter_output() as (w, read):
            for _ in w.iterate(i for i in range(6)):
                time.sleep(0.05)
        self.assertTrue(5 < self.average_speed(read()) < 25, read())

    def test_average_speed_when_animated(self):
        with screen_waiter() as (w, screen):
            for _ in w.iterate(6):
                time.sleep(0.05)
        self.assertTrue(5 < self.average_speed(screen().text()) < 25, screen().text())

    def test_desc_replaces_progress(self):
        with waiter_output() as (w, read):
            list(w.iterate(3, desc="epoch"))
        self.assertIn("epoch: Completed!", read())


class BarStyleTests(unittest.TestCase):
    def final_line(self, style):
        with waiter_output() as (w, read):
            w.settings['iterate']['style'] = style
            w.settings['iterate']['length_progress_bar'] = 10
            list(w.iterate(3))
        return [line for line in read().splitlines() if "Completed!" in line][0]

    def test_ascii(self):
        self.assertIn("[##########]", self.final_line("ascii"))

    def test_dots(self):
        self.assertIn("●" * 10, self.final_line("dots"))

    def test_blocks_is_the_default(self):
        self.assertIn("┤" + "█" * 10 + "├", self.final_line("blocks"))

    def test_unknown_style_is_rejected(self):
        with waiter_output() as (w, _):
            w.settings['iterate']['style'] = "nope"
            with self.assertRaises(ValueError):
                list(w.iterate(3))


class ColorEnvironmentTests(unittest.TestCase):
    def run_waiter(self, env, **kwargs):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "80", "LINES": "24"}):
            os.environ.pop("NO_COLOR", None)
            os.environ.pop("FORCE_COLOR", None)
            os.environ.update(env)
            with contextlib.redirect_stdout(out):
                w = Waiter(**kwargs)
                interactive = w.interactive
                w.warning("coloured?")
                list(w.iterate(3))
                w.close()
        return interactive, out.getvalue()

    def test_colours_by_default(self):
        _, raw = self.run_waiter({}, interactive=True)
        self.assertIn("\x1b[38;2", raw)

    def test_no_color_drops_colour_codes_but_keeps_the_animation(self):
        _, raw = self.run_waiter({"NO_COLOR": "1"}, interactive=True)
        self.assertNotIn("\x1b[38;2", raw)
        self.assertNotIn("\x1b[48;2", raw)
        self.assertIn("\x1b[?25l", raw)  # still the animated mode
        self.assertIn("coloured?", raw)

    def test_empty_no_color_is_ignored(self):
        _, raw = self.run_waiter({"NO_COLOR": ""}, interactive=True)
        self.assertIn("\x1b[38;2", raw)

    def test_force_color_turns_auto_into_animated_output(self):
        self.assertFalse(self.run_waiter({})[0])  # a StringIO is not a TTY
        self.assertTrue(self.run_waiter({"FORCE_COLOR": "1"})[0])
        self.assertFalse(self.run_waiter({"FORCE_COLOR": "0"})[0])

    def test_no_color_wins_over_force_color(self):
        interactive, raw = self.run_waiter({"FORCE_COLOR": "1", "NO_COLOR": "1"})
        self.assertTrue(interactive)
        self.assertNotIn("\x1b[38;2", raw)

    def test_explicit_interactive_argument_wins_over_force_color(self):
        self.assertFalse(self.run_waiter({"FORCE_COLOR": "1"}, interactive=False)[0])


class RemoteInProcessTests(unittest.TestCase):
    """The worker side talking to the parent inside one process: everything but the process boundary."""

    def tearDown(self):
        waiter_module._worker = None

    def test_logs_and_bars_are_drawn_by_the_parent_with_the_workers_name(self):
        with waiter_output() as (w, read):
            remote = w.remote(name="w1")
            remote.warning("from the worker")
            self.assertEqual(list(remote.iterate(range(3), desc="job")), [0, 1, 2])
        out = read()
        warning = [line for line in out.splitlines() if "from the worker" in line][0]
        self.assertIn("WARNING", warning)
        self.assertIn("[w1]", warning)
        self.assertIn("test_waiter.py", warning)  # the caller is the worker's code
        self.assertIn("[w1] job: Completed!", out)
        self.assertIn("3 / 3", out)

    def test_average_speed_of_a_worker_bar(self):
        with waiter_output() as (w, read):
            for _ in w.remote(name="w1").iterate(range(6)):
                time.sleep(0.05)
        speed = float(re.search(r"avg ([\d.]+) it/s", read()).group(1))
        self.assertTrue(5 < speed < 25, read())

    def test_live_bars_of_several_workers_each_get_a_line(self):
        with screen_waiter(width=120) as (w, screen):
            first, second = w.remote(name="a"), w.remote(name="b")
            bars = [first.iterate(range(100), desc="x"), second.iterate(range(100), desc="y")]
            for bar in bars:
                next(bar)
            wait_for(lambda: "[a] x" in screen().text() and "[b] y" in screen().text())
            lines = screen().lines()
            self.assertEqual([line[:5] for line in lines[-2:]], ["[a] x", "[b] y"])
            for bar in bars:
                bar.close()  # abandoned: removed, not left stale
            wait_for(lambda: "[a] x" not in screen().text() and "[b] y" not in screen().text())

    def test_leave_false_hides_the_finished_worker_bar(self):
        with waiter_output() as (w, read):
            remote = w.remote(name="w1")
            list(remote.iterate(range(3), desc="kept"))
            list(remote.iterate(range(3), desc="hidden", leave=False))
        self.assertIn("kept: Completed!", read())
        self.assertNotIn("hidden", read())

    def test_two_bars_of_one_worker_do_not_share_a_line(self):
        with screen_waiter(width=120) as (w, screen):
            remote = w.remote(name="w1")
            outer = remote.iterate(range(100), desc="outer")
            inner = remote.iterate(range(100), desc="inner")
            next(outer)
            next(inner)
            wait_for(lambda: "outer" in screen().text() and "inner" in screen().text())
            outer.close()
            inner.close()

    def test_a_worker_bar_sits_between_the_parents_bars_and_its_status_line(self):
        with screen_waiter(width=120) as (w, screen):
            w.status("pinned")
            remote_bar = w.remote(name="w1").iterate(range(100), desc="remote")
            next(remote_bar)
            wait_for(lambda: "[w1] remote" in screen().text())
            lines = screen().lines()
            self.assertEqual(lines[-1], "pinned")
            self.assertTrue(lines[-2].startswith("[w1] remote"))
            remote_bar.close()

    def test_worker_prints_can_be_captured(self):
        with waiter_output() as (w, read):
            remote = w.remote(name="w1")
            saved = sys.stdout
            try:
                remote.start_capture()
                print("printed in the worker")
            finally:
                sys.stdout = saved
        line = [line for line in read().splitlines() if "printed in the worker" in line][0]
        self.assertIn("PRINT", line)
        self.assertIn("[w1]", line)

    def test_parent_level_filter_applies_to_worker_logs(self):
        with waiter_output() as (w, read):
            w.set_min_level("warning")
            remote = w.remote(name="w1")
            remote.log("quiet")
            remote.error("loud")
        self.assertNotIn("quiet", read())
        self.assertIn("loud", read())

    def test_worker_output_reaches_the_log_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "run.log")
            with waiter_output(log_file=path) as (w, _):
                w.remote(name="w1").log("remembered")
            with open(path, encoding="utf-8") as log:
                self.assertIn("[w1] remembered", log.read())

    def test_reporting_never_raises_even_if_the_parent_is_gone(self):
        class BrokenChannel:
            def send(self, message):
                raise BrokenPipeError("parent is gone")

        remote = RemoteWaiter(BrokenChannel(), name="w1")
        remote.log("nobody is listening")
        self.assertEqual(list(remote.iterate(range(3))), [0, 1, 2])  # the loop itself still runs

    def test_init_worker_binds_the_handle(self):
        with waiter_output() as (w, _):
            with self.assertRaises(RuntimeError):
                get_worker()
            remote = w.remote(name="w1")
            init_worker(remote)
            self.assertIs(get_worker(), remote)

    def test_handle_names_default_to_the_process_name(self):
        with waiter_output() as (w, _):
            self.assertEqual(w.remote().name, multiprocessing.current_process().name)
            self.assertEqual(w.remote(name="mine").name, "mine")

    def test_close_waits_for_nothing_but_still_collects_what_was_sent(self):
        with waiter_output() as (w, read):
            remote = w.remote(name="w1")
            for number in range(200):
                remote.log(f"message {number}")
        self.assertEqual(len(re.findall(r"message \d+", read())), 200)  # a burst right before close()

    def test_a_second_waiter_after_close_gets_a_fresh_channel(self):
        with waiter_output() as (w, _):
            first = w.remote(name="one")
        with waiter_output() as (w, read):
            second = w.remote(name="two")
            second.log("second run")
        self.assertIsNot(first._channel, second._channel)
        self.assertIn("[two] second run", read())


class LifecycleTests(unittest.TestCase):
    def test_close_stops_all_threads_and_is_idempotent(self):
        with contextlib.redirect_stdout(io.StringIO()):
            w = Waiter(interactive=False)
            w.close()
            w.close()
        self.assertFalse(any(t.is_alive() for t in ThreadManager().threads.values()))

    def test_a_new_waiter_works_after_close(self):
        with waiter_output() as (w, _):
            w.log("first")
        with waiter_output() as (w, read):
            w.log("second")
        self.assertIn("second", read())


if __name__ == "__main__":
    unittest.main()
