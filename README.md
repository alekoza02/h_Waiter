# h_waiter

`h_waiter` helps you wait out long-running Python programs without any dependencies: create a `Waiter()`, wrap your loops with `w.iterate(...)` to get colour-graded progress bars with percentage, counter, speed, ETA and total time (nested loops get one line each, and it works with lists, ranges, plain integers and even generators of unknown length), show a spinner for work without a known size, time any block with `with w("label"):` or any function with `@w.timed`, and print levelled, timestamped messages that can optionally show the calling file, line and function. Output is rendered by a background thread, so it stays tidy when the terminal is resized, is kept inside the terminal width, and is flushed and the cursor restored when the program ends, is interrupted with Ctrl+C or crashes. It requires Python 3.10+ and, for the animated output, a terminal with ANSI true-colour support (Windows Terminal and any modern Linux/macOS terminal).

## Usage

```python
from time import sleep
from waiter import Waiter

w = Waiter()

w.log("Starting")
w.successfull("Config loaded")
w.warning("File is very big")
w.error("File not found")

for epoch in w.iterate(3, desc="epoch"):                  # also: a list, a range, a generator...
    for batch in w.iterate(range(50), desc="batch"):      # nested loops: one line each
        w.status(epoch=epoch, loss=1 / (1 + batch))       # a live line pinned at the very bottom
        sleep(0.01)
    w.log(f"epoch {epoch} done")                          # log lines are printed above the live bars

with w.spinner("Downloading"):                            # work without a known size
    sleep(1)

with w("Load data"):                                      # live timer, a permanent line when done
    sleep(1)

@w.timed                                                  # or @w.timed("custom label")
def train():
    sleep(2)

train()
w.close()                                                 # prints a summary of the time spent logging
```

## Features

- **Progress bars** (`w.iterate`): colour gradient from `start_color` to `end_color`, speed, ETA and, when finished, total time and average speed. The speed is smoothed, so the ETA does not jump around. On a narrow terminal the bar shrinks, not the numbers next to it. Generators are consumed lazily, never read ahead to count them; when the size is unknown you get a counter without bar and ETA.
- **Nested bars**: every `iterate` gets its own line at the bottom, in creation order, and finished or abandoned (`break`, exception) bars disappear on their own. `desc="epoch"` replaces the word "Progress". `leave` decides whether a finished bar stays on screen as a permanent line: by default only the outermost loop keeps it, so an inner loop does not print a "Completed!" line on every pass of the outer one (`leave=True` / `leave=False` to override).
- **Status line**: `w.status(loss=0.231, lr=1e-3)` keeps a live line pinned below all the bars, for numbers that keep changing (`w.status("warming up", step=3)` for free text, `w.status()` to remove it). Every call replaces the previous one, so it is cheap to call on every step. It is never written to the log file and is not shown when the output is not animated.
- **Spinner**: `with w.spinner("Downloading"):` shows an animated line while the block runs, then leaves `✔ Downloading ⟶ 3.2 sec` behind (`✘ ... failed after ...` if the block raised). The label can be changed while it runs (`spinner.label = ...`) and several spinners can run at once.
- **Bar styles**: `iterate.style` in `settings.json`: `blocks` (default), `ascii` (`[####----]`, for terminals without the glyphs) or `dots`. The style also picks the spinner frames.
- **Timers**: `with w("label"):` shows the elapsed time live and prints the final time. `@w.timed` does the same for every call of a function. A `Waiter` runs one timer at a time, so a timed function called while another timer is running just runs untimed, and nesting two `with` blocks raises a `RuntimeError`.
- **Log levels**: `log`, `successfull`, `warning`, `error` and `custom_log`. `w.set_min_level("warning")` hides everything below that level (names or numbers; the numbers are the `level` values in `settings.json`).
- **Print capture**: `Waiter(capture_prints=True)` (or `general.capture_prints`) sends every `print()` through the formatter, tagged `PRINT` with the file and line that printed it. It follows the same level filter and log file, and is undone by `close()` or when the program exits. It cannot catch output written below Python (C extensions, subprocesses). Off by default. While live lines are on screen, a plain uncaptured `print()` writes in the middle of them, so use `w.log(...)` or turn the capture on.
- **Log file**: `Waiter(log_file="run.log")` (or `general.log_file`) also writes a plain-text copy: no colours, no progress ticks, only the lines that stay on screen.
- **Plain output when not on a terminal**: when stdout is a pipe or a file (CI logs, `| tee`), output is plain lines without colours, bars or cursor codes. Control it with `Waiter(interactive=True/False)` or `general.interactive` (`"auto"` by default). The `FORCE_COLOR` environment variable makes `"auto"` choose the animated output anyway.
- **`NO_COLOR`**: if the environment variable is set to anything, no colour codes are emitted (the animation stays). It wins over `FORCE_COLOR`. `general.color` (`"auto"`, `true`, `false`) overrides it.
- **Multiprocessing**: worker processes report to the parent's `Waiter`, which draws all their bars and log lines in one place (see below).
- **Safe shutdown**: `close()` is optional and idempotent. On exit, Ctrl+C or an uncaught exception, pending output is flushed, the live lines are removed, the cursor is restored and only then the traceback is printed (without the library's own frames). A new `Waiter` can be created after `close()`.

## Multiprocessing

Worker processes must not write to the terminal themselves, so they send their logs and progress to the parent, which draws everything (one bar per worker task, tagged with the worker's name, next to the parent's own bars and status line):

```python
import multiprocessing
from time import sleep
from waiter import Waiter, get_worker, init_worker

def job(n):
    worker = get_worker()                                   # the handle bound to this process by init_worker
    worker.warning(f"job {n} started")                      # also log, successfull, error, custom_log
    for _ in worker.iterate(range(20), desc=f"job {n}"):    # a bar in the parent, labelled [worker-1]...
        sleep(0.05)
    return n * 2

if __name__ == "__main__":
    w = Waiter()
    with multiprocessing.Pool(4, initializer=init_worker, initargs=(w.remote(capture_prints=True),)) as pool:
        results = pool.map(job, range(10))
    w.close()                                               # after the workers are done
    print(results)
```

- The handle (`w.remote()`) can only be handed to a process when it is created: `Pool(initializer=init_worker, initargs=(w.remote(),))`, or `Process(target=..., args=(w.remote(),))` with `init_worker(remote)` as the first line of the target. It cannot travel as an argument of a task (`pool.map(job, [handle, ...])` raises a `RuntimeError`, like it does for a `multiprocessing.Queue`).
- Workers get `log`, `successfull`, `warning`, `error`, `custom_log` and `iterate(iterable, desc=None, leave=True)`. They follow the parent's log level, colours, bar style and log file, and a log line shows the worker's own file, line and function. `w.remote(name="loader")` sets the label (default `worker-N`).
- `w.remote(capture_prints=True)` also sends the workers' `print()` calls to the parent; without it they write straight to the terminal, in the middle of the live lines.
- Messages are written to a synchronous pipe, so a worker's last message is not lost when the pool is terminated (`with Pool(...)` does that on exit), and reporting never raises in a worker: if the parent is gone the calls are dropped. Call `w.close()` after the workers have finished, not while they are still reporting.
- Developed and tested with the Windows `spawn` start method.

## Configuration

Colours, bar length and style, timer thresholds, log tags and the options above live in `settings.json` next to `waiter.py`; change them there, or at runtime through `w.settings`, for example `w.settings['custom']['style'] = "italic"`.

Only one `Waiter` can be alive at a time.

## Tests

```
python -m unittest discover -s tests -v
```
