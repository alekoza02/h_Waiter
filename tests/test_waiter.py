"""
Run with:  python -m unittest discover -s tests -v   (no extra dependencies)
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from waiter import CMDApi, MathUtils, ThreadManager, Waiter  # noqa: E402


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
