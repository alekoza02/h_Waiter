"""
Worker processes reporting to a parent Waiter, with real processes (Pool and Process).
Run with:  python -m unittest discover -s tests -v
"""
import contextlib
import io
import multiprocessing
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from waiter import Waiter, get_worker, init_worker  # noqa: E402

TASKS = 6


def task(number):
    """Runs inside a worker process."""
    worker = get_worker()
    worker.warning(f"task {number} started")  # (INFO lines don't show their caller by default)
    print(f"printed by task {number}")  # captured: goes to the parent, not straight to the terminal
    for _ in worker.iterate(range(5), desc=f"task {number}"):
        pass
    return number * 2


def process_target(remote):
    init_worker(remote)
    worker = get_worker()
    worker.warning("hello from a Process")
    for _ in worker.iterate(range(3), desc="solo"):
        pass


def run_pool(processes=2):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        w = Waiter(interactive=False)
        try:
            with multiprocessing.Pool(processes, initializer=init_worker, initargs=(w.remote(capture_prints=True),)) as pool:
                results = pool.map(task, range(TASKS))
            # leaving the `with` terminates the pool: nothing the workers sent may be lost by that
        finally:
            w.close()
    return results, out.getvalue()


class PoolTests(unittest.TestCase):
    def test_nothing_is_lost_when_the_pool_is_terminated(self):
        for attempt in range(3):  # a lost last message would show up as a missing line, not on every run
            results, text = run_pool()
            self.assertEqual(results, [number * 2 for number in range(TASKS)])
            self.assertEqual(len(re.findall(r"task \d+: Completed!", text)), TASKS, text)
            self.assertEqual(len(re.findall(r"task \d+ started", text)), TASKS, text)
            self.assertEqual(len(re.findall(r"printed by task \d+", text)), TASKS, text)

    def test_lines_carry_the_worker_name_and_the_workers_own_caller(self):
        _, text = run_pool()
        started = [line for line in text.splitlines() if "started" in line]
        self.assertEqual(len(started), TASKS)
        for line in started:
            self.assertRegex(line, r"\[worker-\d+\]")
            self.assertIn("test_multiprocessing.py", line)  # the worker's file, not waiter.py's
            self.assertIn(" - task", line)  # ... and the worker's function
        printed = [line for line in text.splitlines() if "printed by task" in line]
        self.assertTrue(all("PRINT" in line and re.search(r"\[worker-\d+\]", line) for line in printed))

    def test_tasks_are_spread_over_the_workers(self):
        _, text = run_pool(processes=2)
        self.assertEqual(len(set(re.findall(r"\[(worker-\d+)\]", text))), 2)

    def test_after_close_stdout_is_normal_again(self):
        real = sys.stdout
        run_pool()
        self.assertIs(sys.stdout, real)


class ProcessTests(unittest.TestCase):
    def test_a_plain_process_can_report_too(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            w = Waiter(interactive=False)
            try:
                process = multiprocessing.Process(target=process_target, args=(w.remote(name="solo-1"),))
                process.start()
                process.join(timeout=60)
            finally:
                w.close()
        text = out.getvalue()
        self.assertEqual(process.exitcode, 0)
        self.assertRegex(text, r"\[solo-1\].*hello from a Process")
        self.assertIn("[solo-1] solo: Completed!", text)


if __name__ == "__main__":
    unittest.main()
