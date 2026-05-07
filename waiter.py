import shutil
import threading
import os
import types
import sys
from pathlib import Path
from time import perf_counter, sleep
from datetime import datetime
import math
import re; ansi_escape = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
from queue import Queue
import sys
from itertools import tee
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


def time_function(func, *args, **kwargs):
    def wrapper(*args, **kwargs):
        start_timer = perf_counter()
        func(*args, **kwargs)
        stop_timer = perf_counter()
        args[0].tot_compute_time += stop_timer - start_timer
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


    @staticmethod
    def get_normalized_color(color):
        if type(color) == str:
            return int(color, 16)
        elif type(color[0]) == int and any(c > 1 for c in color):
            color = [c / 255 for c in color]
        return color


class ThreadManager:
    _instance = None
    _lock = threading.Lock()
    _running = True
    RESPONSIVNESS_UPDATE_INTERVAL = 0.01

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
        
        self._instance.threads = {}
        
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

        if thread_id in self.threads:
            print(f"Thread with ID '{thread_id}' already exists.")
            print(f"Waiting for existing threads to finish before exiting [{[t.name for t in self.threads.values() if t.is_alive()]}].")
            self.wait_for_threads()
            raise KeyError("Thread ID already exist!")

        self.threads[thread_id] = thread
        
        thread.start()
        return thread
    

    def _on_sigint(self, sig, frame):
        self._running = False
        self._cleanup()

        print("\033[?25h", end="")
        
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
        print("\n")
        # filtered_tb = self._filter_traceback(tb) # Might be needed in other Python versions, but heavy
        exc_value.__traceback__ = self._filter_traceback(exc_value.__traceback__)
        self._prev_excepthook(exc_type, exc_value, tb)


    def _cleanup(self):
        self._running = False
        for thread in list(self.threads.values()):
            while thread.is_alive():
                thread.join(timeout=0.01)
                if not self._running:
                    break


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
        elapsed = 0
        while self.thread_manager._running:

            if elapsed >= 0.5:
                elapsed -= 0.5
                self.old_terminal_size = self.current_terminal_size
                self.current_terminal_size = shutil.get_terminal_size()

                if self.old_terminal_size != self.current_terminal_size:
                    self.FLAG_terminal_size_changed = True
            
            elapsed += self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL
            sleep(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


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


class Waiter:

    def __init__(self):

        self.start_time = perf_counter()
        self.tot_compute_time = 0

        self.cmd = CMDApi()
        self.cmd.hide_cursor()
        self.thread_manager = ThreadManager()

        self.history = []
        self.buffer = Queue()

        self.settings = json.load(open(Path(__file__).parent / "settings.json", "r"))

        self.thread_manager.create_thread('prompt_flush', self.__prompt_flush)


    def __prompt_flush(self):

        cached_reset_code = self.cmd.get_reset_code()

        while self.thread_manager._running:

            ending = ""
            terminal_width = self.cmd.current_terminal_size.columns
            terminal_height = self.cmd.current_terminal_size.lines

            history_slice = slice(None, None) if self.settings['general']['flush_whole_history_on_size_change'] else slice(-terminal_height, None)

            if self.cmd.FLAG_terminal_size_changed:
                self.cmd.FLAG_terminal_size_changed = False
                print("\033c", end="")
                for output in self.history[history_slice]:
                    if output.endswith(("\n", "\r")):
                        ending = output[-1]
                        ending_slice = slice(None, -1)
                    output_truncated = self.cmd.truncate_fast(output, terminal_width)
                    print(f"{output_truncated[ending_slice]}{cached_reset_code}", end=ending, flush=True)

            ending = ""
            while not self.buffer.empty():
                save, output = self.buffer.get()
                if output.endswith(("\n", "\r")):
                    ending = output[-1]
                    ending_slice = slice(None, -1)
                output_truncated = self.cmd.truncate_fast(output, terminal_width)
                print(f"{output_truncated[ending_slice]}{cached_reset_code}", end=ending, flush=True)
            
                if save:
                    self.history.append(output)
            sleep(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


    def iterate(self, iterable):
        
        start_compute_timer = perf_counter()

        if type(iterable) == int:
            iterable = range(iterable)

        if type(iterable) == float:
            iterable = range(int(iterable))

        char_map = {
            0: "▏",
            1: "▎",
            2: "▍",
            3: "▌",
            4: "▋",
            5: "▊",
            6: "▉",
            7: "█"
        }

        self.tot_compute_time += perf_counter() - start_compute_timer

        progress_bar_length = self.settings['iterate']['length_progress_bar']

        if hasattr(iterable, "__len__"):
            iterable_len = len(iterable)
        else:
            iterable, tmp_gen = tee(iterable)
            iterable_len = sum(1 for _ in tmp_gen)

        update_frequency = iterable_len // (progress_bar_length * 8) if iterable_len >= progress_bar_length * 8 else 1
        
        start_color = [int(color, 16) for color in self.settings["iterate"]["start_color"]]
        end_color = [int(color, 16) for color in self.settings["iterate"]["end_color"]]

        iterations_per_second = 0        
        iteration_timer_start = -1

        for index, item in enumerate(iterable):

            iteration_timer_end = perf_counter()
            start_compute_timer = perf_counter()    
            
            if (index % update_frequency == 0 and index != iterable_len - 1) or index == iterable_len - 1:
                progress = index / iterable_len
                filled_length = int(progress_bar_length * progress)
                remainder = int((progress_bar_length * progress - filled_length) * 8)
                unfilled_length = progress_bar_length - filled_length - 1

                interp_color = MathUtils.interp_oklch(start_color, end_color, progress)
                start_iterate_code = self.cmd.get_foreground_color_code(*interp_color)

                precision = 5 - len(str(int(progress * 100))) - 1 
                its = f" | ({iterations_per_second:.0f} it/s)"
        
                buffer = f"\r{start_iterate_code}Progress:  ┤{char_map[7] * filled_length}{char_map.get(remainder, '')}{' ' * unfilled_length}├ {progress * 100:.{precision}f}% | {index:0>{len(str(iterable_len))}} / {iterable_len}{its}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\r"
                self.buffer.put((False, buffer))
            
            dt = perf_counter() - start_compute_timer
            self.tot_compute_time += dt

            if iteration_timer_start != -1:
                iterations_per_second = 1 / (iteration_timer_end - iteration_timer_start)
            iteration_timer_start = perf_counter()

            yield item

        index += 1
        progress = index / iterable_len
        filled_length = int(progress_bar_length * progress)
        remainder = int((progress_bar_length * progress - filled_length) * 8)
        unfilled_length = progress_bar_length - filled_length - 1

        interp_color = MathUtils.interp_oklch(start_color, end_color, progress)
        start_iterate_code = self.cmd.get_foreground_color_code(*interp_color)

        precision = 5 - len(str(int(progress * 100))) - 1 
        its = f" | ({iterations_per_second:.0f} it/s)"
        buffer = f"\r{start_iterate_code}Completed! ┤{char_map[7] * progress_bar_length}├ {progress * 100:.{precision}f}% | {index:0^{len(str(iterable_len))}} / {iterable_len}{its}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\n"
        self.buffer.put((True, buffer))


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
        

    def __write(self, *args, settings=None):

        if settings is None:
            settings = self.settings['log']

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

        frame = sys._getframe(2)
        function_name = frame.f_code.co_name
        file_name = Path(frame.f_code.co_filename).name
        line_number = frame.f_lineno

        caller = f"[{f'{file_name}: {line_number} - {function_name}':^30}] " if settings['show_caller'] else ""

        buffer = f"{combination_code}{time}{message_type}{caller}{reset_code}{message}\n"
        self.buffer.put((True, buffer))
        
    
    def close(self):
        self.log(f"Logging finished after: {(tot_program_timer := perf_counter() - self.start_time):.2f} seconds.")
        self.log(f"Logging took {100 * self.tot_compute_time / tot_program_timer:.2f}% of the total compute time ({self.tot_compute_time:.2f}s).")
        while not self.buffer.empty():
            _, value = self.buffer.get()
            print(f"{value}", flush=True, end="")
        self.cmd.show_cursor()
        self.thread_manager.wait_for_threads()


    def __call__(self, message:str = ""):
        self.timing_message = message
        return self


    @time_function
    def __enter__(self):
        self.start_timer_time = datetime.now()
        self.thread_manager.create_thread("timer", self.__print_timer)
        return self


    def __print_timer(self):
        name_len = self.settings['timer']['name_len']

        start_color = [int(color, 16) for color in self.settings["timer"]["start_color"]]
        end_color = [int(color, 16) for color in self.settings["timer"]["end_color"]]

        if not self.thread_manager.threads['timer'] is None:
            self.process_start = datetime.now()
            while getattr(self.thread_manager.threads['timer'], "do_run", True):
                self.elapsed = (datetime.now() - self.start_timer_time).total_seconds()

                interp_color = MathUtils.interp_oklch(start_color, end_color, self.elapsed / self.settings['timer']['fast_execution_time_threshold'])
                self.start_timer_code = self.cmd.get_foreground_color_code(*interp_color)

                buffer = f"\r{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer started at: {self.process_start.strftime("%H:%M:%S")}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\r"
                self.buffer.put((False, buffer))
                sleep(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)
        

    @time_function
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.thread_manager.threads['timer'].do_run = False
        self.thread_manager.threads['timer'].join()
        del self.thread_manager.threads['timer']
        name_len = self.settings['timer']['name_len']
        if not (self.settings['timer']['overwrite_fast_executions'] and self.elapsed < self.settings['timer']['fast_execution_time_threshold']):
            buffer = f"\r{self.start_timer_code}[{self.timing_message:^{name_len}}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer finished at: {datetime.now().strftime("%H:%M:%S")}{self.cmd.get_reset_code()}{self.cmd.get_clear_remaining_line_code()}\n"
            self.buffer.put((True, buffer))
        else:
            buffer = f"\r{" " * 89}\r"
            self.buffer.put((True, buffer))


if __name__ == "__main__":

    print("")
    print("Start from here...")
    piramid_size = 10
    print("\n" * (piramid_size - 1), end="")
    print(f"\033[{piramid_size - 1}A", end="") # Move up
    print("\033[s", end="") # Save cursor position
    for i in range(piramid_size):
        for j in range(i):
            print(f"{i}" * (j + 1))
        sleep(0.5)

        if i != piramid_size - 1:
            print("\033[u", end="") # Restore cursor position

    # quit()

    w = Waiter()

    w.settings['custom']['style'] = "italic"
    
    w.log("Hello, World!")
    w.successfull("File uploaded successfully.")
    w.warning("File is very big.")
    w.error("File not found!")
    w.custom_log("This is a custom message.")

    with w("Timing for loop"):
        for i in w.iterate(50):
            sleep(0.1)
        for i in w.iterate(20):
            sleep(0.1)

    for i in range(5):
        sleep(1)
        w.log(f"Logging some information... {i}")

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
