# h_waiter

`h_waiter` helps you wait out long-running Python programs without any dependencies: create a `Waiter()`, wrap your loops with `w.iterate(...)` to get a colour-graded progress bar with percentage, counter, iterations per second and ETA (it works with lists, ranges, plain integers and even generators of unknown length), time any block with `with w("label"):` or any function with `@w.timed`, and print levelled, timestamped messages that can optionally show the calling file, line and function. Output is rendered by a background thread, so it stays tidy when the terminal is resized, is truncated to the terminal width, and is flushed and the cursor restored when the program ends, is interrupted with Ctrl+C or crashes. It requires Python 3.10+ and, for the animated output, a terminal with ANSI true-colour support (Windows Terminal and any modern Linux/macOS terminal).

## Usage

```python
from time import sleep
from waiter import Waiter

w = Waiter()

w.log("Starting")
w.successfull("Config loaded")
w.warning("File is very big")
w.error("File not found")

for item in w.iterate(range(100)):      # also: a list, an int, a generator...
    sleep(0.05)

with w("Load data"):                    # live timer, printed as a permanent line when done
    sleep(1)

@w.timed                                # or @w.timed("custom label")
def train():
    sleep(2)

train()
w.close()                               # prints a summary of the time spent logging
```

## Features

- **Progress bar** (`w.iterate`): colour gradient from `start_color` to `end_color`, `it/s` and ETA. Generators are consumed lazily, never read ahead to count them; when the size is unknown you get a counter without bar and ETA.
- **Timers**: `with w("label"):` shows the elapsed time live and prints the final time. `@w.timed` does the same for every call of a function. A `Waiter` runs one timer at a time, so a timed function called while another timer is running just runs untimed, and nesting two `with` blocks raises a `RuntimeError`.
- **Log levels**: `log`, `successfull`, `warning`, `error` and `custom_log`. `w.set_min_level("warning")` hides everything below that level (names or numbers; the numbers are the `level` values in `settings.json`).
- **Print capture**: `Waiter(capture_prints=True)` (or `general.capture_prints`) sends every `print()` through the formatter, tagged `PRINT` with the file and line that printed it. It follows the same level filter and log file, and is undone by `close()` or when the program exits. It cannot catch output written below Python (C extensions, subprocesses). Off by default.
- **Log file**: `Waiter(log_file="run.log")` (or `general.log_file`) also writes a plain-text copy: no colours, no progress ticks, only the lines that stay on screen.
- **Plain output when not on a terminal**: when stdout is a pipe or a file (CI logs, `| tee`), output is plain lines without colours, bars or cursor codes. Control it with `Waiter(interactive=True/False)` or `general.interactive` (`"auto"` by default).
- **Safe shutdown**: `close()` is optional and idempotent. On exit, Ctrl+C or an uncaught exception, pending output is flushed, the cursor is restored and tracebacks hide the library's own frames. A new `Waiter` can be created after `close()`.

## Configuration

Colours, bar length, timer thresholds, log tags and the options above live in `settings.json` next to `waiter.py`; change them there, or at runtime through `w.settings`, for example `w.settings['custom']['style'] = "italic"`.

Only one `Waiter` can be alive at a time.

## Tests

```
python -m unittest discover -s tests -v
```
