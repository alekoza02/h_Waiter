import functools
import itertools
import multiprocessing
import shutil
import threading
import os
import types
import sys
import traceback
from pathlib import Path
from time import perf_counter, sleep
from datetime import datetime
import math
import re; ansi_escape = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
from queue import Queue, Empty
import operator
import json
import atexit
import signal

def cache_ANSI_codes(func, *args, **kwargs):
    cache = {}
    def wrapper(*args, **kwargs):
        key = (args, tuple(kwargs.items()))
        if key not in cache:
            cache[key] = func(*args, **kwargs)
        return cache[key]
    return wrapper


def time_function(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        start_timer = perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            args[0].tot_compute_time += perf_counter() - start_timer
    return wrapper


class MathUtils:
    @staticmethod
    def interp_oklch(rgb1, rgb2, t):
        t = max(0.0, min(1.0, t))
        
        def to_lab(c):
            r, g, b = [x / 12.92 if (x := v / 255.0) <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for v in c]
            l, m, s = (0.41222147 * r + 0.53633254 * g + 0.05144599 * b) ** (1 / 3), (0.2119035 * r + 0.68069955 * g + 0.10739696 * b) ** (1/3), (0.08830246 * r + 0.28171884 * g + 0.6299787 * b) ** (1/3)
            return 0.21045426 * l + 0.79361779 * m - 0.00407205 * s, 1.9779985 * l - 2.4285922 * m + 0.45059371 * s, 0.02590404 * l + 0.78277177 * m - 0.80867577 * s

        (L1, a1, b1), (L2, a2, b2) = to_lab(rgb1), to_lab(rgb2)
        h1, h2 = math.atan2(b1, a1), math.atan2(b2, a2)
        
        L = L1 + t * (L2 - L1)
        C = math.hypot(a1, b1) + t * (math.hypot(a2, b2) - math.hypot(a1, b1))
        h = h1 + t * (((h2 - h1 + math.pi) % (2 * math.pi)) - math.pi)
        
        a, b = C * math.cos(h), C * math.sin(h)
        l, m, s = (L + 0.39633778 * a + 0.21580376 * b) ** 3, (L - 0.10556135 * a - 0.06385417 * b) ** 3, (L - 0.08948418 * a - 1.29148555 * b) ** 3
        
        return tuple(int(max(0.0, min(255.0, 255.0 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1/2.4) - 0.055)))) for c in (4.07674166 * l - 3.30771159 * m + 0.23096993 * s, -1.26843801 * l + 2.6097574 * m - 0.3413194 * s, -0.00419609 * l - 0.70341861 * m + 1.7076147 * s))


class ThreadManager:
    _instance = None
    _lock = threading.Lock()
    RESPONSIVNESS_UPDATE_INTERVAL = 0.01
    JOIN_TIMEOUT = 2.0

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(ThreadManager, cls).__new__(cls)
                    cls._instance._initialized = False
        return cls._instance


    def __init__(self):
        if self._initialized:
            return
        
        self.threads = {}
        self._stop = threading.Event()
        self.crash_hook = None  # called by the excepthook before the traceback is printed
        
        self._prev_excepthook = sys.excepthook
        sys.excepthook = self._excepthook

        atexit.register(self._cleanup)

        self._prev_sigint = None
        if threading.current_thread() is threading.main_thread():
            current = signal.getsignal(signal.SIGINT)
            if current != self._on_sigint:
                self._prev_sigint = current
            signal.signal(signal.SIGINT, self._on_sigint)

        self._initialized = True


    def create_thread(self, thread_id, target, *args, **kwargs):
        thread = threading.Thread(target=target, args=args, kwargs=kwargs)
        thread.daemon = True
        thread.name = thread_id

        existing = self.threads.get(thread_id)
        if existing is not None and existing.is_alive():
            raise KeyError(f"Thread with ID '{thread_id}' is already running.")

        self.threads[thread_id] = thread
        
        thread.start()
        return thread
    

    @property
    def _running(self):
        return not self._stop.is_set()


    def wait_interval(self, seconds):
        '''Interruptible sleep: returns early (True) as soon as a stop is requested.'''
        return self._stop.wait(seconds)


    def restart(self):
        '''Re-arm after a previous shutdown, so a new Waiter can be created after close().'''
        if self._stop.is_set():
            self.threads = {name: t for name, t in self.threads.items() if t.is_alive()}
            self._stop.clear()


    def _on_sigint(self, sig, frame):
        self._stop.set()
        self._cleanup()

        if sys.stdout.isatty():
            print("\033[?25h", end="", file=sys.__stdout__ or sys.stdout)
        
        if callable(self._prev_sigint):
            self._prev_sigint(sig, frame)
        else:
            raise KeyboardInterrupt


    def _filter_traceback(self, tb):
        library_file = os.path.abspath(__file__)

        frames = []
        current = tb
        while current is not None:
            if os.path.abspath(current.tb_frame.f_code.co_filename) != library_file:
                frames.append(current)
            current = current.tb_next

        new_tb = None
        for frame_tb in reversed(frames):
            new_tb = types.TracebackType(
                new_tb,
                frame_tb.tb_frame,
                frame_tb.tb_lasti,
                frame_tb.tb_lineno
            )
        return new_tb


    def _excepthook(self, exc_type, exc_value, tb):
        # Tear the live region down first: the traceback must not be written under (and later erased with) it.
        if self.crash_hook is not None:
            try:
                self.crash_hook()
            except Exception:
                pass
        print("\n", file=sys.__stdout__ or sys.stdout)
        # filtered_tb = self._filter_traceback(tb) # Might be needed in other Python versions, but heavy
        exc_value.__traceback__ = self._filter_traceback(exc_value.__traceback__)
        self._prev_excepthook(exc_type, exc_value, tb)


    def _cleanup(self):
        self._stop.set()
        deadline = perf_counter() + self.JOIN_TIMEOUT
        for thread in list(self.threads.values()):
            if thread is threading.current_thread():
                continue
            thread.join(timeout=max(0.0, deadline - perf_counter()))


    def wait_for_threads(self):
        self._cleanup()


class CMDApi:

    escape_start = "\033["
    set_foreground_color = "38;2;"
    set_background_color = "48;2;"
    reset_code = "0"
    escape_end = "m"
    color_enabled = True  # False: colour codes become "" (NO_COLOR); styles, cursor movement etc. still work

    def __init__(self):
        self.old_terminal_size = shutil.get_terminal_size()
        self.current_terminal_size = self.old_terminal_size
        self.FLAG_terminal_size_changed = False
        
        self.thread_manager = ThreadManager()
        self.thread_manager.create_thread("terminal_size_watcher", self.__check_terminal_size)

    @staticmethod
    def truncate_fast(s, max_width):
        visible = 0
        last_end = 0

        for m in ansi_escape.finditer(s):
            start, end = m.span()

            # visible chars before this ANSI block
            chunk_len = start - last_end

            if visible + chunk_len >= max_width:
                return s[:last_end + (max_width - visible)]

            visible += chunk_len
            last_end = end  # skip ANSI completely

        # tail after last ANSI
        tail_len = len(s) - last_end

        if visible + tail_len >= max_width:
            return s[:last_end + (max_width - visible)]

        return s

    def __check_terminal_size(self):
        while not self.thread_manager.wait_interval(0.5):
            self.old_terminal_size = self.current_terminal_size
            self.current_terminal_size = shutil.get_terminal_size()

            if self.old_terminal_size != self.current_terminal_size:
                self.FLAG_terminal_size_changed = True


    @cache_ANSI_codes
    def get_foreground_color_code(self, r, g, b):
        '''
        Accepted values: 
        - int (0-255) 
        - hex string (0x00 - 0xFF)
        '''
        try:    
            if type(r) == str or type(g) == str or type(b) == str:
                r, g, b = int(r, 16), int(g, 16), int(b, 16)
        
            if r == -1 and g == -1 and b == -1:
                return ""
            
            return f"{self.escape_start}{self.set_foreground_color}{r};{g};{b}{self.escape_end}" if self.color_enabled else ""
        except ValueError:
            return ""           
 
    @cache_ANSI_codes
    def get_background_color_code(self, r, g, b):
        '''
        Accepted values: 
        - int (0-255) 
        - hex string (0x00 - 0xFF)
        '''
        try:
            if type(r) == str or type(g) == str or type(b) == str:
                r, g, b = int(r, 16), int(g, 16), int(b, 16)
            
            if r == -1 and g == -1 and b == -1:
                return ""

            return f"{self.escape_start}{self.set_background_color}{r};{g};{b}{self.escape_end}" if self.color_enabled else ""
        except ValueError:
            return ""           

    @cache_ANSI_codes
    def get_style_code(self, style):
        '''
        Accepted styles:
        - bold
        - dim
        - italic
        - underline
        - blink
        - reverse
        - hidden
        - strikethrough
        '''
        styles = {
            "bold": "1",
            "dim": "2",
            "italic": "3",
            "underline": "4",
            "blink": "5",
            "reverse": "7",
            "hidden": "8",
            "strikethrough": "9"
        }
        return f"{self.escape_start}{styles.get(style, '0')}{self.escape_end}"

    @cache_ANSI_codes
    def get_combination_code(self, fg_r, fg_g, fg_b, bg_r, bg_g, bg_b, style=None):
        codes = []
        codes.append(self.get_foreground_color_code(fg_r, fg_g, fg_b))
        codes.append(self.get_background_color_code(bg_r, bg_g, bg_b))
        if style:
            codes.append(self.get_style_code(style))
        return ''.join(codes)

    @cache_ANSI_codes
    def get_reset_code(self):
        return f"{self.escape_start}{self.reset_code}{self.escape_end}"


    @cache_ANSI_codes
    def get_clear_remaining_line_code(self):
        return f"{self.escape_start}K"

    def show_cursor(self):
        print("\033[?25h", end="")
    
    
    def hide_cursor(self):
        print("\033[?25l", end="")


BAR_STYLES = {
    "blocks": {"left": "┤", "right": "├", "fill": "█", "partials": "▏▎▍▌▋▊▉█", "empty": " ",
               "spinner": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", "ok": "✔", "fail": "✘"},
    "ascii": {"left": "[", "right": "]", "fill": "#", "partials": "", "empty": "-",
              "spinner": "|/-\\", "ok": "OK", "fail": "!!"},
    "dots": {"left": "", "right": "", "fill": "●", "partials": "", "empty": "○",
             "spinner": "⣾⣽⣻⢿⡿⣟⣯⣷", "ok": "✔", "fail": "✘"},
}

UNSIZED_UPDATE_INTERVAL = 0.05
STATUS_SLOT = "__status__"  # the live line set by Waiter.status(): always the last one of the region


class _BarState:
    """Smoothed speed and ETA of one progress bar, fed with (completed, time) samples."""
    SMOOTHING = 0.3

    def __init__(self, total, now):
        self.total = total
        self.start = now
        self.last_completed = 0
        self.last_time = now
        self.rate = None

    def update(self, completed, now):
        """Returns (iterations per second, seconds left or None)."""
        elapsed = now - self.last_time
        if elapsed > 0 and completed > self.last_completed:
            window_rate = (completed - self.last_completed) / elapsed
            self.rate = window_rate if self.rate is None else self.SMOOTHING * window_rate + (1 - self.SMOOTHING) * self.rate
            self.last_completed, self.last_time = completed, now
        eta = (self.total - completed) / self.rate if (self.total and self.rate) else None
        return self.rate or 0.0, eta


def _tracked(iterable, report, bar_length, live=True, min_interval=0.0, clock=perf_counter):
    """
    Yield the items of `iterable` and call report(kind, completed, total, now) while doing so:
    "start" once, before the first item (always: it gives the bar its start time, even when nothing is drawn),
    "update" (throttled, only if `live`), "final" once everything was consumed, or "abort" if the
    generator is closed early (break / exception), so the owner can remove its bar.
    The iterable is never consumed to count it: len(), then length_hint(), else total=None.
    """
    if type(iterable) == int:
        iterable = range(iterable)
    elif type(iterable) == float:
        iterable = range(int(iterable))

    try:
        total = len(iterable)
    except TypeError:
        total = operator.length_hint(iterable, 0) or None

    update_frequency = max(1, total // (bar_length * 8)) if total else 1
    interval = min_interval if total else max(min_interval, UNSIZED_UPDATE_INTERVAL)
    completed = 0
    last_sent = None
    finished = False
    report("start", 0, total, clock())
    try:
        for item in iterable:
            if live:
                now = clock()
                due = completed % update_frequency == 0 if total else True
                is_last = bool(total) and completed == total - 1
                if last_sent is None or is_last or (due and now - last_sent >= interval):
                    last_sent = now
                    report("update", completed, total, now)
            yield item
            completed += 1
        finished = True
        report("final", completed, total, clock())
    finally:
        if not finished:
            report("abort", completed, total, clock())


class _Spinner:
    """Context manager returned by Waiter.spinner(): an animated line while the block runs."""
    INTERVAL = 0.08

    def __init__(self, waiter, label):
        self._waiter = waiter
        self.label = label  # may be changed while the spinner runs

    def __enter__(self):
        self._slot = f"spinner-{next(self._waiter._slot_ids)}"
        self._start = perf_counter()
        if self._waiter.interactive:
            self._waiter._put_live(self._slot, self._render)
        return self

    def _render(self):
        waiter = self._waiter
        elapsed = perf_counter() - self._start
        frames = waiter._bar_style()["spinner"]
        frame = frames[int(elapsed / self.INTERVAL) % len(frames)]
        color = waiter.cmd.get_foreground_color_code(*waiter._rgb(waiter.settings["iterate"]["end_color"]))
        return f"{color}{frame}{waiter.cmd.get_reset_code()} {self.label} {elapsed:.1f}s"

    def __exit__(self, exc_type, exc_value, traceback_):
        waiter = self._waiter
        elapsed = perf_counter() - self._start
        ok = exc_type is None
        color = waiter.cmd.get_foreground_color_code(*waiter.settings["successfull" if ok else "error"]["fg_color"])
        mark = waiter._bar_style()["ok" if ok else "fail"]
        outcome = f"{self.label} ⟶ {elapsed:.1f} sec" if ok else f"{self.label} failed after {elapsed:.1f} sec"
        waiter._put_finish(self._slot, f"{color}{mark}{waiter.cmd.get_reset_code()} {outcome}\n")
        return False


def _visible_line(line):
    """What a line shows once carriage-return redraws (progress bars of other libraries) are applied: its last piece."""
    segments = [part for part in line.split("\r") if part]
    return segments[-1] if segments else ""


class _StdoutCapture:
    '''File-like object that sends everything written to it, line by line, to a Waiter.'''

    def __init__(self, waiter, real_stdout):
        self._waiter = waiter
        self._real = real_stdout
        self._pending = ""
        self._pending_caller = None
        self._lock = threading.Lock()

    def write(self, text):
        frame = sys._getframe(1)
        caller = (frame.f_code.co_name, frame.f_code.co_filename, frame.f_lineno)

        with self._lock:
            had_pending, pending_caller = bool(self._pending), self._pending_caller
            *lines, self._pending = (self._pending + text).split("\n")
            # A line that was started by an earlier write() keeps the caller that started it.
            first_caller = pending_caller if had_pending else caller
            self._pending_caller = pending_caller if (had_pending and not lines) else caller

        for index, line in enumerate(lines):
            self._waiter._print_line(line, first_caller if index == 0 else caller)
        return len(text)

    def flush(self):
        pass

    def flush_pending(self):
        '''Emit a last line that never got its newline (e.g. print("x", end="")).'''
        with self._lock:
            rest, self._pending = self._pending, ""
            caller = self._pending_caller
        if rest:
            self._waiter._print_line(rest, caller)

    def __getattr__(self, name):  # isatty(), encoding, fileno()... behave like the real stdout
        return getattr(self._real, name)


class _Channel:
    """
    One-way pipe from any number of worker processes to the parent: a Pipe plus a write lock.
    Unlike multiprocessing.Queue (whose background feeder thread may still hold messages when a Pool is
    terminated) a send is in the pipe when it returns, so a worker's last message is never lost.
    Like a Queue it can only be handed to a process when that process is created
    (Process(args=...) or Pool(initargs=...)), not through the arguments of a task.
    """

    def __init__(self):
        self._reader, self._writer = multiprocessing.Pipe(duplex=False)
        self._lock = multiprocessing.Lock()

    def send(self, message):
        with self._lock:
            self._writer.send(message)

    def poll(self, timeout=0.0):
        return self._reader.poll(timeout)

    def recv(self):
        return self._reader.recv()


def _process_label():
    process = multiprocessing.current_process()
    match = re.search(r"PoolWorker-(\d+)$", process.name)
    return f"worker-{match.group(1)}" if match else process.name


class RemoteWaiter:
    """
    The worker-process side of a Waiter, from `Waiter.remote()`: the same log methods and `iterate`, but nothing
    is drawn here. Every call is sent to the parent process, which renders it among its own output.
    Reporting never raises: if the parent is gone, the calls are silently dropped.
    """

    def __init__(self, channel, name=None, live=True, capture_prints=False):
        self._channel = channel
        self._name = name
        self._live = live
        self.capture_prints = capture_prints
        self._bars = 0
        self._capture = None

    @property
    def name(self):
        """How the parent labels this worker; by default "worker-N" for pool workers."""
        return self._name or _process_label()

    @name.setter
    def name(self, value):
        self._name = value

    def _send(self, *message):
        try:
            self._channel.send(message)
        except (OSError, ValueError, EOFError):  # a progress report must never crash the worker
            pass

    def _log(self, key, args):
        frame = sys._getframe(2)  # _log <- log / warning / ... <- the caller
        self._send("log", key, " ".join(map(str, args)), (frame.f_code.co_name, frame.f_code.co_filename, frame.f_lineno), self.name)

    def log(self, *args):
        self._log("log", args)

    def successfull(self, *args):
        self._log("successfull", args)

    def warning(self, *args):
        self._log("warning", args)

    def error(self, *args):
        self._log("error", args)

    def custom_log(self, *args):
        self._log("custom", args)

    def _print_line(self, line, caller):  # called by _StdoutCapture
        self._send("log", "print", _visible_line(line), caller, self.name)

    def start_capture(self):
        """Send every print() of this process to the parent (see init_worker)."""
        if self._capture is None:
            self._capture = _StdoutCapture(self, sys.stdout)
            sys.stdout = self._capture

    def iterate(self, iterable, desc=None, leave=True):
        """Like Waiter.iterate: the parent draws the bar (with this worker's name) and keeps its speed / ETA."""
        self._bars += 1
        key = (os.getpid(), id(self), self._bars)

        def report(kind, completed, total, now):
            self._send("bar", kind, key, self.name, desc, completed, total, now, leave)

        # 0.05 s between reports: a very fast loop must not flood the pipe (the first and last item always get through).
        # Timestamps are only ever compared with each other (same bar, same process), so perf_counter is fine here.
        yield from _tracked(iterable, report, 40, live=self._live, min_interval=0.05)


_worker = None


def init_worker(remote):
    """
    Call this first thing in every worker process, to bind it to the parent's Waiter:

        w = Waiter()
        with multiprocessing.Pool(4, initializer=init_worker, initargs=(w.remote(),)) as pool: ...

    (or call it at the top of a `multiprocessing.Process` target). The handle can only travel through
    `initargs` / `Process(args=...)`, not through the arguments of a task. Inside the workers `get_worker()`
    returns it.
    """
    global _worker
    _worker = remote
    if ThreadManager._instance is not None:  # forked worker: don't let the parent's crash hook run in this process
        ThreadManager._instance.crash_hook = None
    if isinstance(sys.stdout, _StdoutCapture):  # ... nor the parent's print capture, whose queue nobody reads here
        sys.stdout = sys.stdout._real
    if remote.capture_prints:
        remote.start_capture()


def get_worker():
    """The RemoteWaiter bound to this process by init_worker()."""
    if _worker is None:
        raise RuntimeError("init_worker() has not been called in this process")
    return _worker


class Waiter:

    def __init__(self, log_file=None, interactive=None, capture_prints=None):
        '''
        capture_prints: route every print() through the formatter, tagged "PRINT" (default: general.capture_prints).
        It is undone by close() / program exit. Output written below the Python level (C extensions,
        subprocesses) is not caught.
        log_file: also write a plain-text copy of the output to this path (default: general.log_file).
        interactive: True = animated colour output; False = plain lines only (no colours, bars or cursor codes),
        meant for pipes, files and CI logs; None = general.interactive, which defaults to "auto" (a TTY check).
        '''

        self.start_time = perf_counter()
        self.tot_compute_time = 0

        # Progress bars use non-ASCII glyphs: avoid UnicodeEncodeError on cp1252 / piped consoles.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")

        self.thread_manager = ThreadManager()
        self.thread_manager.restart()

        self.history = []
        self.buffer = Queue()

        with open(Path(__file__).parent / "settings.json", "r", encoding="utf-8") as settings_file:
            self.settings = json.load(settings_file)

        if interactive is None:
            interactive = self.settings['general'].get('interactive', "auto")
        if interactive == "auto":
            # FORCE_COLOR (https://force-color.org) asks for the animated output even when stdout is not a TTY.
            interactive = sys.stdout.isatty() or os.environ.get("FORCE_COLOR", "") not in ("", "0")
        self.interactive = bool(interactive)

        # NO_COLOR (https://no-color.org) wins over everything: no colour codes, the animation stays.
        color = self.settings['general'].get('color', "auto")
        color_enabled = not os.environ.get("NO_COLOR") if color == "auto" else bool(color)

        self.cmd = CMDApi()
        self.cmd.color_enabled = color_enabled
        if self.interactive:
            self.cmd.hide_cursor()

        self._bar_style()  # fail early on an unknown `iterate.style`

        # The "live region": lines redrawn in place at the bottom of the terminal (progress bars, spinners, the
        # timer...). Everything else is printed above it. Touched only by the flush thread (and by _finalize).
        self._live = {}
        self._region_drawn = []
        self._slot_ids = itertools.count(1)
        self._active_bars = set()
        self._bars_lock = threading.Lock()
        self._channel = None  # created by remote(), together with the thread that reads it
        self._remote_bars = {}

        log_file = log_file or self.settings['general'].get('log_file')
        self._log_file = open(log_file, "a", encoding="utf-8") if log_file else None

        self._closed = False
        self._timer_thread = None
        self._timer_stop = None
        self.timing_message = ""
        atexit.register(self._finalize)

        # Everything the Waiter prints itself goes here, so it never loops back into the capture.
        self._out = sys.stdout
        self._capture = None

        self.thread_manager.crash_hook = self._finalize
        self.thread_manager.create_thread('prompt_flush', self.__prompt_flush)

        if capture_prints is None:
            capture_prints = self.settings['general'].get('capture_prints', False)
        if capture_prints:
            self._capture = _StdoutCapture(self, self._out)
            sys.stdout = self._capture


    def _print_line(self, line, caller):
        # Called by _StdoutCapture; `caller` is (function, file, line) of the print() that wrote it.
        self.__write(_visible_line(line), settings=self.settings['print'], caller=caller)


    def __to_file(self, output):
        # Plain-text copy of everything that stays on screen: no colours, no \r redraws.
        if self._log_file is None:
            return
        text = ansi_escape.sub("", output).replace("\r", "")
        if text.strip():
            self._log_file.write(text.rstrip("\n") + "\n")
            self._log_file.flush()


    def _put_line(self, text):
        """A permanent line (ends with a newline): printed above the live region and kept in the history."""
        self.buffer.put(("line", text))


    def _put_live(self, slot, value):
        """Create / replace a live line. `value` is a string or a zero-argument callable (evaluated on every tick)."""
        self.buffer.put(("live", slot, value))


    def _put_finish(self, slot, text=None):
        """Remove a live line and, if `text` is given, leave it behind as a permanent line."""
        self.buffer.put(("finish", slot, text))


    def _rgb(self, hex_color):
        return [int(channel, 16) for channel in hex_color]


    def _bar_style(self):
        name = self.settings['iterate'].get('style', "blocks")
        try:
            return BAR_STYLES[name]
        except KeyError:
            raise ValueError(f"Unknown bar style '{name}', expected one of {list(BAR_STYLES)}") from None


    def __fit(self, text, width, reset):
        # One column less than the terminal: a line that fills the last column can auto-wrap and break the line count.
        text = text.replace("\r", "").rstrip("\n")
        return f"{self.cmd.truncate_fast(text, max(width - 1, 1))}{reset}"


    def __emit_plain(self, text):
        # Non-interactive output: no colours, no redraws.
        plain = ansi_escape.sub("", text).replace("\r", "")
        if plain.strip():
            print(plain.rstrip("\n"), flush=True, file=self._out)


    def __region(self, width, height, reset):
        lines = []
        slots = [slot for slot in self._live if slot != STATUS_SLOT]
        if STATUS_SLOT in self._live:
            slots.append(STATUS_SLOT)  # pinned at the bottom, below bars created after it
        for value in [self._live[slot] for slot in slots]:
            try:
                text = value() if callable(value) else value
            except Exception:
                continue  # a broken renderer must not take the flush thread down
            if text:
                lines.append(self.__fit(text, width, reset))
        return lines[-max(height - 1, 1):]


    def __draw(self, perm_lines, width, height, reset):
        """Erase the live region, print the new permanent lines, draw the region again (one write: no flicker)."""
        region = self.__region(width, height, reset)
        if not perm_lines and region == self._region_drawn:
            return

        out = []
        if self._region_drawn:
            up = len(self._region_drawn) - 1  # the cursor rests at the end of the region's last line
            out.append("\r" + (f"\033[{up}A" if up else "") + "\033[J")
        out.extend(self.__fit(text, width, reset) + "\n" for text in perm_lines)
        out.append("\n".join(region))
        print("".join(out), end="", flush=True, file=self._out)
        self._region_drawn = region


    def __redraw_all(self, width, height, reset):
        history_slice = slice(None, None) if self.settings['general']['flush_whole_history_on_size_change'] else slice(-height, None)
        lines = "".join(self.__fit(text, width, reset) + "\n" for text in self.history[history_slice])
        print("\033c\033[?25l" + lines, end="", flush=True, file=self._out)  # "\033c" also shows the cursor again
        self._region_drawn = []


    def __tick(self, width, height, reset):
        """Apply every queued message, then update the screen (or the plain output) once."""
        permanent = []
        while True:
            try:
                message = self.buffer.get_nowait()
            except Empty:
                break
            kind = message[0]
            if kind == "line":
                permanent.append(message[1])
            elif kind == "live":
                if message[2] is None:
                    self._live.pop(message[1], None)
                else:
                    self._live[message[1]] = message[2]
            elif kind == "finish":
                self._live.pop(message[1], None)
                if message[2]:
                    permanent.append(message[2])

        if self.interactive:
            self.__draw(permanent, width, height, reset)
        else:
            for text in permanent:
                self.__emit_plain(text)

        for text in permanent:
            self.history.append(text)
            self.__to_file(text)


    def __prompt_flush(self):

        cached_reset_code = self.cmd.get_reset_code()
        error_reported = False

        while self.thread_manager._running:

            try:
                size = self.cmd.current_terminal_size

                if self.cmd.FLAG_terminal_size_changed:
                    self.cmd.FLAG_terminal_size_changed = False
                    if self.interactive:
                        self.__redraw_all(size.columns, size.lines, cached_reset_code)

                self.__tick(size.columns, size.lines, cached_reset_code)
            except Exception:
                # Keep the flush thread alive: a dead thread silently stops all output.
                if not error_reported:
                    error_reported = True
                    traceback.print_exc(file=sys.__stderr__)

            self.thread_manager.wait_interval(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


    # Messages below general.min_level (a number, or one of these names) are dropped.
    LEVELS = {"log": 10, "successfull": 20, "custom": 20, "warning": 30, "error": 40}

    MIN_BAR_LENGTH = 10


    @staticmethod
    def _format_duration(seconds):
        if seconds is None:
            return "--:--"
        seconds = int(seconds)
        hours, rest = divmod(seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


    @staticmethod
    def _format_rate(rate):
        return f"{rate:.0f}" if rate >= 10 else f"{rate:.1f}"


    def _format_progress(self, completed, total, rate, eta, elapsed, final, desc=None, prefix=""):
        """
        One progress line (no newline, no cursor codes).
        total=None means "unknown size": counter and rate only, no bar / percentage / ETA.
        eta: estimated seconds left, None while it can't be estimated yet (not shown on the final line, which
        shows the total time and the average speed instead).
        """
        style = self._bar_style()
        start_color, end_color = (self._rgb(self.settings["iterate"][key]) for key in ("start_color", "end_color"))
        head = (f"{desc}: Completed!" if desc else "Completed!") if final else (f"{desc}: " if desc else "Progress: ")
        its = f" | ({'avg ' if final else ''}{self._format_rate(rate)} it/s)"
        extra = f" | took {self._format_duration(elapsed)}" if final else (f" | ETA {self._format_duration(eta)}" if total else "")

        if total is None:
            code = self.cmd.get_foreground_color_code(*start_color)
            return f"{prefix}{code}{head} {completed}{its}{extra}{self.cmd.get_reset_code()}"

        configured_length = self.settings['iterate']['length_progress_bar']
        progress = min(completed / total, 1.0) if total else 1.0
        code = self.cmd.get_foreground_color_code(*MathUtils.interp_oklch(start_color, end_color, progress))
        precision = 5 - len(str(int(progress * 100))) - 1
        counter = f"{completed:0>{len(str(total))}} / {total}"

        def build(bar_length):
            if final:
                bar = style["fill"] * bar_length
            else:
                filled_length = int(bar_length * progress)
                if style["partials"]:
                    remainder = int((bar_length * progress - filled_length) * 8)
                    bar = f"{style['fill'] * filled_length}{style['partials'][remainder]}{style['empty'] * max(bar_length - filled_length - 1, 0)}"
                else:
                    bar = f"{style['fill'] * filled_length}{style['empty'] * (bar_length - filled_length)}"
            return f"{prefix}{code}{head} {style['left']}{bar}{style['right']} {progress * 100:.{precision}f}% | {counter}{its}{extra}{self.cmd.get_reset_code()}"

        line = build(configured_length)
        if self.interactive:
            # Shrink the bar, not the numbers next to it (ETA, time...), when the terminal is too narrow for the line.
            excess = len(ansi_escape.sub("", line)) - (self.cmd.current_terminal_size.columns - 1)
            if excess > 0 and configured_length > self.MIN_BAR_LENGTH:
                line = build(max(self.MIN_BAR_LENGTH, configured_length - excess))
        return line


    def iterate(self, iterable, desc=None, leave=None):
        """
        Yield the items of `iterable` (a list, a range, an int, a generator...) and show a progress bar.
        Bars can be nested: every loop gets its own line.
        desc: text shown instead of "Progress".
        leave: keep the finished bar on screen as a permanent line. Default: only for the outermost loop, so an inner
        loop does not print a "Completed!" line on every pass of the outer one.
        """
        self._bar_style()
        slot = f"bar-{next(self._slot_ids)}"
        with self._bars_lock:
            nested = bool(self._active_bars)
            self._active_bars.add(slot)
        if leave is None:
            leave = not nested

        state = None

        def report(kind, completed, total, now):
            nonlocal state
            start_compute_timer = perf_counter()
            if kind == "start":
                state = _BarState(total, now)
                return
            elapsed = now - state.start
            if kind == "update":
                rate, eta = state.update(completed, now)
                self._put_live(slot, self._format_progress(completed, total, rate, eta, elapsed, False, desc))
            elif kind == "final":
                average = completed / elapsed if elapsed > 0 else 0.0
                self._put_finish(slot, self._format_progress(completed, total, average, None, elapsed, True, desc) + "\n" if leave else None)
            else:
                self._put_finish(slot)
            self.tot_compute_time += perf_counter() - start_compute_timer

        try:
            yield from _tracked(iterable, report, self.settings['iterate']['length_progress_bar'], live=self.interactive)
        finally:
            with self._bars_lock:
                self._active_bars.discard(slot)


    def remote(self, name=None, capture_prints=False):
        """
        A handle for worker processes: their logs and progress bars are sent here and drawn by this Waiter,
        tagged with the worker's name ("worker-1"...), among everything else. Pass it when the processes
        are created (it cannot travel through the arguments of a task):

            w = Waiter()
            with multiprocessing.Pool(4, initializer=init_worker, initargs=(w.remote(),)) as pool:
                ...   # in the task function: get_worker().iterate(...), get_worker().log(...)

        capture_prints: the workers' print() calls are sent here too (otherwise they write straight to the
        terminal, in the middle of the live lines). Call close() after the workers have finished.
        """
        if self._channel is None:
            self._channel = _Channel()
            self.thread_manager.create_thread("remote_listener", self.__listen_remote)
        return RemoteWaiter(self._channel, name=name, live=self.interactive, capture_prints=capture_prints)


    def __listen_remote(self):
        channel = self._channel
        error_reported = False
        while self.thread_manager._running:
            try:
                if channel.poll(0.05):
                    self.__handle_remote(channel.recv())
            except (EOFError, OSError):
                break
            except Exception:
                if not error_reported:  # a bad message must not stop the others
                    error_reported = True
                    traceback.print_exc(file=sys.__stderr__)


    def __drain_remote(self):
        """After the listener has stopped: whatever the workers already sent is still in the pipe."""
        try:
            while self._channel.poll(0):
                self.__handle_remote(self._channel.recv())
        except (EOFError, OSError):
            pass


    def __handle_remote(self, message):
        if message[0] == "log":
            _, key, text, caller, origin = message
            self.__write(text, settings=self.settings[key], caller=caller, origin=origin)
            return

        _, kind, key, origin, desc, completed, total, now, leave = message
        slot = ("remote", key)
        state = self._remote_bars.get(key)
        if state is None:
            state = self._remote_bars[key] = _BarState(total, now)
        elapsed = now - state.start
        prefix = f"[{origin}] "
        if kind == "start":
            return  # the state above is all it is for: the bar's start time
        if kind == "update":
            if self.interactive:
                rate, eta = state.update(completed, now)
                self._put_live(slot, self._format_progress(completed, total, rate, eta, elapsed, False, desc, prefix))
        elif kind == "final":
            del self._remote_bars[key]
            average = completed / elapsed if elapsed > 0 else 0.0
            self._put_finish(slot, self._format_progress(completed, total, average, None, elapsed, True, desc, prefix) + "\n" if leave else None)
        else:
            self._remote_bars.pop(key, None)
            self._put_finish(slot)


    def status(self, text=None, **values):
        """
        A live status line pinned below everything else, for numbers that keep changing:
        `w.status(loss=0.231, lr=1e-3)` shows `loss=0.231  lr=0.001`; `w.status("warming up", step=3)` shows
        `warming up  step=3`. Every call replaces the previous line; `w.status()` removes it. It is never written
        to the log file, and not shown at all when the output is not animated.
        """
        parts = ([str(text)] if text else []) + [f"{name}={value:.4g}" if isinstance(value, float) else f"{name}={value}" for name, value in values.items()]
        if not parts:
            self._put_live(STATUS_SLOT, None)
        elif self.interactive:
            settings = self.settings['status']
            code = self.cmd.get_combination_code(*settings['fg_color'], *settings['bg_color'], settings['style'])
            self._put_live(STATUS_SLOT, f"{code}{'  '.join(parts)}{self.cmd.get_reset_code()}")


    def spinner(self, label="Working"):
        """
        `with w.spinner("Downloading"):` shows an animated line while the block runs, then leaves a
        "✔ Downloading ⟶ 3.2 sec" line behind ("✘ ... failed after" if the block raised).
        """
        return _Spinner(self, label)


    @time_function
    def log(self, *args):
        self.__write(*args, settings=self.settings['log'])


    @time_function
    def successfull(self, *args):
        self.__write(*args, settings=self.settings['successfull'])
        

    @time_function
    def warning(self, *args):
        self.__write(*args, settings=self.settings['warning'])
        

    @time_function
    def error(self, *args):
        self.__write(*args, settings=self.settings['error'])


    @time_function
    def custom_log(self, *args):
        self.__write(*args, settings=self.settings['custom'])
        

    def set_min_level(self, level):
        '''Hide every message below `level`: a number or "log" / "successfull" / "warning" / "error".'''
        if isinstance(level, str):
            if level not in self.LEVELS:
                raise ValueError(f"Unknown level '{level}', expected one of {list(self.LEVELS)}")
            level = self.LEVELS[level]
        self.settings['general']['min_level'] = level


    def __write(self, *args, settings=None, caller=None, origin=None):

        if settings is None:
            settings = self.settings['log']

        min_level = self.settings['general'].get('min_level', 0)
        if isinstance(min_level, str):
            min_level = self.LEVELS[min_level]
        if settings.get('level', 0) < min_level:
            return

        put_time = settings['show_current_time']
        fg_color = settings['fg_color']
        bg_color = settings['bg_color']
        style = settings['style']
        name = settings['name']

        combination_code = self.cmd.get_combination_code(*fg_color, *bg_color, style)
        reset_code = self.cmd.get_reset_code()
        message = f"{' '.join(map(str, args))}"
        message_type = f"[{name:^9}] " + (f"[{origin}] " if origin else "")
        time = f"[{datetime.now().strftime('%H:%M:%S')}] " if put_time else ""

        if caller is None:
            frame = sys._getframe(3)
            caller = (frame.f_code.co_name, frame.f_code.co_filename, frame.f_lineno)
        function_name, file_name, line_number = caller[0], Path(caller[1]).name, caller[2]

        caller = f"[{f'{file_name}: {line_number} - {function_name}':^30}] " if settings['show_caller'] else ""

        buffer = f"{combination_code}{time}{message_type}{caller}{reset_code}{message}\n"
        self._put_line(buffer)
        
    
    def close(self):
        self.log(f"Logging finished after: {(tot_program_timer := perf_counter() - self.start_time):.2f} seconds.")
        self.log(f"Logging took {100 * self.tot_compute_time / tot_program_timer:.2f}% of the total compute time ({self.tot_compute_time:.2f}s).")
        self._finalize()


    def _finalize(self):
        '''
        Idempotent shutdown, also registered with atexit so an uncaught exception still
        flushes pending output and restores the cursor.
        Threads are stopped first, so nothing else is reading the queue while it is drained.
        '''
        if self._closed:
            return
        self._closed = True

        if self.thread_manager.crash_hook == self._finalize:
            self.thread_manager.crash_hook = None

        self.thread_manager.wait_for_threads()
        if self._channel is not None:
            self.__drain_remote()
        if self._capture is not None:
            self._capture.flush_pending()

        try:
            size = self.cmd.current_terminal_size
            reset = self.cmd.get_reset_code()
            self.__tick(size.columns, size.lines, reset)
            if self.interactive:  # whatever is still live (an abandoned bar...) goes away
                self._live.clear()
                self.__draw([], size.columns, size.lines, reset)
        finally:
            if self._capture is not None:
                if sys.stdout is self._capture:  # don't undo a redirect somebody else installed after us
                    sys.stdout = self._out
                self._capture = None

            if self.interactive:
                self.cmd.show_cursor()

        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None


    def __call__(self, message:str = ""):
        self.timing_message = message
        return self


    def timed(self, label=None):
        '''
        Decorator that times every call of a function, like `with w(label):` around its body.
        Use it bare (`@w.timed`) or with a label (`@w.timed("load data")`); the default label is the function name.
        A Waiter runs one timer at a time, so a timed function called while another timer is
        running (nested or recursive calls) just runs untimed.
        '''
        def decorate(func, name):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                if self._timer_thread is not None:
                    return func(*args, **kwargs)
                with self(name):
                    return func(*args, **kwargs)
            return wrapper

        if callable(label):
            return decorate(label, label.__qualname__)
        return lambda func: decorate(func, label or func.__qualname__)


    @time_function
    def __enter__(self):
        if self._timer_thread is not None:
            raise RuntimeError("Timers cannot be nested: a Waiter runs one timer at a time.")

        cfg = self.settings['timer']
        self._timer_colors = (
            [int(color, 16) for color in cfg["start_color"]],
            [int(color, 16) for color in cfg["end_color"]],
        )

        # Everything __exit__ reads is initialised here, so a very short `with` block can't hit a missing attribute.
        self.start_timer_time = datetime.now()
        self.process_start = self.start_timer_time
        self.elapsed = 0.0
        self.start_timer_code = self.__timer_color(0.0)

        self._timer_stop = threading.Event()
        self._timer_thread = self.thread_manager.create_thread("timer", self.__print_timer)
        return self


    def __timer_color(self, elapsed):
        start_color, end_color = self._timer_colors
        threshold = self.settings['timer']['fast_execution_time_threshold']
        return self.cmd.get_foreground_color_code(*MathUtils.interp_oklch(start_color, end_color, elapsed / threshold))


    def __print_timer(self):
        name_len = self.settings['timer']['name_len']
        stop = self._timer_stop
        reset = self.cmd.get_reset_code()

        while self.thread_manager._running and not stop.is_set():
            self.elapsed = (datetime.now() - self.start_timer_time).total_seconds()
            self.start_timer_code = self.__timer_color(self.elapsed)

            if self.interactive:
                self._put_live("timer", f"{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {reset}| Timer started at: {self.process_start.strftime('%H:%M:%S')}{reset}")
            stop.wait(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


    @time_function
    def __exit__(self, exc_type, exc_val, exc_tb):
        self._timer_stop.set()
        self._timer_thread.join()
        self._timer_thread = None
        self.thread_manager.threads.pop("timer", None)

        # Final values computed here (the timer thread is stopped), not whatever the last tick left behind.
        self.elapsed = (datetime.now() - self.start_timer_time).total_seconds()
        self.start_timer_code = self.__timer_color(self.elapsed)

        name_len = self.settings['timer']['name_len']
        reset = self.cmd.get_reset_code()
        if not (self.settings['timer']['overwrite_fast_executions'] and self.elapsed < self.settings['timer']['fast_execution_time_threshold']):
            self._put_finish("timer", f"{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {reset}| Timer finished at: {datetime.now().strftime('%H:%M:%S')}{reset}\n")
        else:
            self._put_finish("timer")


if __name__ == "__main__":

    # CONCEPT TESTING
    # print("")
    # print("Start from here...")
    # piramid_size = 10
    # print("\n" * (piramid_size - 1), end="")
    # print(f"\033[{piramid_size - 1}A", end="") # Move up
    # print("\033[s", end="") # Save cursor position
    # for i in range(piramid_size):
    #     for j in range(i):
    #         print(f"{i}" * (j + 1))
    #     sleep(0.5)

    #     if i != piramid_size - 1:
    #         print("\033[u", end="") # Restore cursor position
    # quit()

    w = Waiter()

    w.settings['custom']['style'] = "italic"
    
    w.log("Hello, World!")
    w.successfull("File uploaded successfully.")
    w.warning("File is very big.")
    w.error("File not found!")
    w.custom_log("This is a custom message.")

    for i in w.iterate(50):
        sleep(0.1)
    for i in w.iterate(20):
        sleep(0.1)

    with w("Sleep operation (0.1 seconds)"):
        sleep(0.1)
    with w("Sleep operation (0.4 seconds)"):
        sleep(0.4)
    with w("Sleep operation (0.3 seconds)"):
        sleep(0.3)
    with w("Sleep operation (0.9 seconds)"):
        sleep(0.9)
    with w("Sleep operation (0.2 seconds)"):
        sleep(0.2)
    with w("Sleep operation (0.3 seconds)"):
        sleep(0.3)


    w.close()
