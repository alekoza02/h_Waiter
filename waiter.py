import functools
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
from queue import Queue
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
            
            return f"{self.escape_start}{self.set_foreground_color}{r};{g};{b}{self.escape_end}"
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

            return f"{self.escape_start}{self.set_background_color}{r};{g};{b}{self.escape_end}"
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
        self.interactive = sys.stdout.isatty() if interactive == "auto" else bool(interactive)

        self.cmd = CMDApi()
        if self.interactive:
            self.cmd.hide_cursor()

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

        self.thread_manager.create_thread('prompt_flush', self.__prompt_flush)

        if capture_prints is None:
            capture_prints = self.settings['general'].get('capture_prints', False)
        if capture_prints:
            self._capture = _StdoutCapture(self, self._out)
            sys.stdout = self._capture


    def _print_line(self, line, caller):
        # Called by _StdoutCapture; `caller` is (function, file, line) of the print() that wrote it.
        segments = [part for part in line.split("\r") if part]  # keep what a "\r" progress redraw ends up showing
        self.__write(segments[-1] if segments else "", settings=self.settings['print'], caller=caller)


    def __to_file(self, output):
        # Plain-text copy of everything that stays on screen: no colours, no \r redraws.
        if self._log_file is None:
            return
        text = ansi_escape.sub("", output).replace("\r", "")
        if text.strip():
            self._log_file.write(text.rstrip("\n") + "\n")
            self._log_file.flush()


    def __emit_plain(self, save, output):
        # Non-interactive output: only lines that stay on screen, without colours or \r redraws.
        if not save:
            return
        text = ansi_escape.sub("", output).replace("\r", "")
        if text.strip():
            print(text.rstrip("\n"), flush=True, file=self._out)


    def __emit(self, output, terminal_width, reset_code):
        # Split off the single trailing newline / carriage return first, so truncation can never eat visible text.
        ending = ""
        if output.endswith(("\n", "\r")):
            ending = output[-1]
            output = output[:-1]
        print(f"{self.cmd.truncate_fast(output, terminal_width)}{reset_code}", end=ending, flush=True, file=self._out)


    def __prompt_flush(self):

        cached_reset_code = self.cmd.get_reset_code()
        error_reported = False

        while self.thread_manager._running:

            try:
                terminal_width = self.cmd.current_terminal_size.columns
                terminal_height = self.cmd.current_terminal_size.lines

                history_slice = slice(None, None) if self.settings['general']['flush_whole_history_on_size_change'] else slice(-terminal_height, None)

                if self.cmd.FLAG_terminal_size_changed:
                    self.cmd.FLAG_terminal_size_changed = False
                    if self.interactive:
                        print("\033c", end="", file=self._out)
                        for output in self.history[history_slice]:
                            self.__emit(output, terminal_width, cached_reset_code)

                while not self.buffer.empty():
                    save, output = self.buffer.get()
                    if self.interactive:
                        self.__emit(output, terminal_width, cached_reset_code)
                    else:
                        self.__emit_plain(save, output)

                    if save:
                        self.history.append(output)
                        self.__to_file(output)
            except Exception:
                # Keep the flush thread alive: a dead thread silently stops all output.
                if not error_reported:
                    error_reported = True
                    traceback.print_exc(file=sys.__stderr__)

            self.thread_manager.wait_interval(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


    # Messages below general.min_level (a number, or one of these names) are dropped.
    LEVELS = {"log": 10, "successfull": 20, "custom": 20, "warning": 30, "error": 40}

    PROGRESS_CHARS = "▏▎▍▌▋▊▉█"
    UNSIZED_UPDATE_INTERVAL = 0.05


    @staticmethod
    def _format_duration(seconds):
        if seconds is None:
            return "--:--"
        seconds = int(seconds)
        hours, rest = divmod(seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


    def __format_progress(self, completed, total, rate, final, start_color, end_color, eta=None):
        '''
        Builds one progress line.
        total=None means "unknown size": counter and rate only, no bar / percentage / ETA.
        eta is the estimated seconds left (None while it can't be estimated yet); it is not shown on the final line.
        '''
        label = "Completed!" if final else "Progress: "
        its = f" | ({rate:.0f} it/s)"
        tail = f"{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}"
        ending = "\n" if final else "\r"

        if total is None:
            code = self.cmd.get_foreground_color_code(*start_color)
            return f"\r{code}{label} {completed}{its}{tail}{ending}"

        bar_length = self.settings['iterate']['length_progress_bar']
        progress = min(completed / total, 1.0) if total else 1.0

        if final:
            bar = self.PROGRESS_CHARS[7] * bar_length
        else:
            filled_length = int(bar_length * progress)
            remainder = int((bar_length * progress - filled_length) * 8)
            unfilled_length = bar_length - filled_length - 1
            bar = f"{self.PROGRESS_CHARS[7] * filled_length}{self.PROGRESS_CHARS[remainder]}{' ' * max(unfilled_length, 0)}"

        code = self.cmd.get_foreground_color_code(*MathUtils.interp_oklch(start_color, end_color, progress))
        precision = 5 - len(str(int(progress * 100))) - 1
        counter = f"{completed:0>{len(str(total))}} / {total}"
        eta_text = "" if final else f" | ETA {self._format_duration(eta)}"
        return f"\r{code}{label} ┤{bar}├ {progress * 100:.{precision}f}% | {counter}{its}{eta_text}{tail}{ending}"


    def iterate(self, iterable):

        start_compute_timer = perf_counter()

        if type(iterable) == int:
            iterable = range(iterable)

        if type(iterable) == float:
            iterable = range(int(iterable))

        progress_bar_length = self.settings['iterate']['length_progress_bar']

        # Never consume the iterable just to count it: use len(), then length_hint(), else run "unsized".
        try:
            total = len(iterable)
        except TypeError:
            total = operator.length_hint(iterable, 0) or None

        update_frequency = max(1, total // (progress_bar_length * 8)) if total else 1

        start_color = [int(color, 16) for color in self.settings["iterate"]["start_color"]]
        end_color = [int(color, 16) for color in self.settings["iterate"]["end_color"]]

        iterations_per_second = 0
        iteration_timer_start = -1
        last_update = -1
        completed = 0

        self.tot_compute_time += perf_counter() - start_compute_timer
        loop_start = perf_counter()

        for item in iterable:

            iteration_timer_end = perf_counter()
            start_compute_timer = iteration_timer_end

            if not self.interactive:
                should_update = False
            elif total:
                should_update = completed % update_frequency == 0 or completed == total - 1
            else:
                should_update = iteration_timer_end - last_update >= self.UNSIZED_UPDATE_INTERVAL

            if should_update:
                last_update = iteration_timer_end
                # Average speed since the start (not the last iteration): much steadier than the instantaneous it/s.
                eta = (iteration_timer_end - loop_start) / completed * (total - completed) if total and completed else None
                self.buffer.put((False, self.__format_progress(completed, total, iterations_per_second, False, start_color, end_color, eta)))

            self.tot_compute_time += perf_counter() - start_compute_timer

            if iteration_timer_start != -1 and iteration_timer_end > iteration_timer_start:
                iterations_per_second = 1 / (iteration_timer_end - iteration_timer_start)
            iteration_timer_start = perf_counter()

            yield item
            completed += 1

        self.buffer.put((True, self.__format_progress(completed, total, iterations_per_second, True, start_color, end_color)))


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


    def __write(self, *args, settings=None, caller=None):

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
        message_type = f"[{name:^9}] "
        time = f"[{datetime.now().strftime('%H:%M:%S')}] " if put_time else ""

        if caller is None:
            frame = sys._getframe(3)
            caller = (frame.f_code.co_name, frame.f_code.co_filename, frame.f_lineno)
        function_name, file_name, line_number = caller[0], Path(caller[1]).name, caller[2]

        caller = f"[{f'{file_name}: {line_number} - {function_name}':^30}] " if settings['show_caller'] else ""

        buffer = f"{combination_code}{time}{message_type}{caller}{reset_code}{message}\n"
        self.buffer.put((True, buffer))
        
    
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

        self.thread_manager.wait_for_threads()
        if self._capture is not None:
            self._capture.flush_pending()
        while not self.buffer.empty():
            save, value = self.buffer.get()
            if self.interactive:
                print(f"{value}", flush=True, end="", file=self._out)
            else:
                self.__emit_plain(save, value)
            if save:
                self.__to_file(value)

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

        while self.thread_manager._running and not stop.is_set():
            self.elapsed = (datetime.now() - self.start_timer_time).total_seconds()
            self.start_timer_code = self.__timer_color(self.elapsed)

            if self.interactive:
                buffer = f"\r{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer started at: {self.process_start.strftime('%H:%M:%S')}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\r"
                self.buffer.put((False, buffer))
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
        if not (self.settings['timer']['overwrite_fast_executions'] and self.elapsed < self.settings['timer']['fast_execution_time_threshold']):
            buffer = f"\r{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer finished at: {datetime.now().strftime('%H:%M:%S')}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\n"
            self.buffer.put((True, buffer))
        else:
            buffer = "\r" + " " * 89 + "\r"
            self.buffer.put((True, buffer))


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
