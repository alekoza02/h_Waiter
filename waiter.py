import shutil
import threading
import sys
from pathlib import Path
from time import perf_counter, sleep
from datetime import datetime
import math

import sys

def cache_ANSI_codes(func, *args, **kwargs):
    cache = {}
    def wrapper(*args, **kwargs):
        key = (args, tuple(kwargs.items()))
        if key not in cache:
            cache[key] = func(*args, **kwargs)
        return cache[key]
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
    _running = True
    RESPONSIVNESS_UPDATE_INTERVAL = 0.1

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(ThreadManager, cls).__new__(cls)
                    cls._instance.threads = {}
        return cls._instance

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
    
    def wait_for_threads(self):
        self._running = False
        for thread in self.threads.values():
            if not thread is None and thread.is_alive():
                thread.join()
        self.threads.clear()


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


class Waiter:

    def __init__(self):

        self.start_time = perf_counter()

        self.cmd = CMDApi()
        self.thread_manager = ThreadManager()
        self.settings = {
            'log' : {
                'fg_color': (-1, -1, -1),
                'bg_color': (-1, -1, -1),
                'style': None,
                'name' : "INFO",
                'show_current_time' : True,
                'show_caller' : False
            },
            'successfull' : {
                'fg_color': ("0x4f", "0xff", "0x8f"),
                'bg_color': (-1, -1, -1),
                'style': None,
                'name' : "SUCCESS",
                'show_current_time' : True,
                'show_caller' : True
            },
            'warning' : {
                'fg_color': ("0xeb", "0xc7", "0x15"),
                'bg_color': (-1, -1, -1),
                'style': None,
                'name' : "WARNING",
                'show_current_time' : True,
                'show_caller' : True
            },
            'error' : {
                'fg_color': ("0xdc", "0x14", "0x3c"),
                'bg_color': (-1, -1, -1),
                'style': None,
                'name' : "ERROR",
                'show_current_time' : True,
                'show_caller' : True
            },
            'custom' : {
                'fg_color': ("0x94", "0xb1", "0xff"),
                'bg_color': (-1, -1, -1),
                'style': None,
                'name' : "CUSTOM",
                'show_current_time' : True,
                'show_caller' : True
            },
            'timer' : {
                'overwrite_fast_executions' : False,
                'fast_execution_time_threshold' : 1.0,
            },
            'iterate' : {
                'length_progress_bar' : 40
            }
        }


    def iterate(self, iterable):
        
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

        for index, item in enumerate(iterable):
        
            if self.cmd.FLAG_terminal_size_changed or index == 0:
                self.cmd.FLAG_terminal_size_changed = False
                self.settings['iterate']['length_progress_bar'] = max(4, self.cmd.current_terminal_size.columns - 26 - 2 * len(str(len(iterable))))
                buffer = ""

            progress_bar_length = self.settings['iterate']['length_progress_bar']

            update_frequency = len(iterable) // (progress_bar_length * 8) if len(iterable) >= progress_bar_length * 8 else 1
            
            if (index % update_frequency == 0 and index != len(iterable) - 1) or index == len(iterable) - 1:
                index += 1
                progress = index / len(iterable)
                filled_length = int(progress_bar_length * progress)
                remainder = int((progress_bar_length * progress - filled_length) * 8)
                unfilled_length = progress_bar_length - filled_length - 1

                interp_color = MathUtils.interp_oklch([int("0xdc", 16), int("0x14", 16), int("0x3c", 16)], [int("0x4f", 16), int("0xff", 16), int("0x8f", 16)], progress)
                start_iterate_code = self.cmd.get_foreground_color_code(*interp_color)

                precision = 5 - len(str(int(progress * 100))) - 1
                if index != len(iterable):
                    buffer = f"\r{start_iterate_code}Progress:  ┤{char_map[7] * filled_length}{char_map.get(remainder, '')}{' ' * unfilled_length}├ {progress * 100:.{precision}f}% | {index:0>{len(str(len(iterable)))}} / {len(iterable)}{self.cmd.get_reset_code()}"
                    print(buffer, end="", flush=True)
                else:
                    print(f"\r{start_iterate_code}Completed! ┤{char_map[7] * progress_bar_length}├ {progress * 100:.{precision}f}% | {index:0^{len(str(len(iterable)))}} / {len(iterable)}{self.cmd.get_reset_code()}", end="\n", flush=True)

            yield item


    def log(self, *args):
        self.__write(*args, settings=self.settings['log'])


    def successfull(self, *args):
        self.__write(*args, settings=self.settings['successfull'])
        

    def warning(self, *args):
        self.__write(*args, settings=self.settings['warning'])
        

    def error(self, *args):
        self.__write(*args, settings=self.settings['error'])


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

        buffer = f"{combination_code}{time}{message_type}{caller}{reset_code}{message}"
        print(buffer)
        
    
    def close(self):
        self.thread_manager.wait_for_threads()
        print("\n")
        self.log(f"Logging finished after: {perf_counter() - self.start_time:.2f} seconds.")
        print("\n")


    def __call__(self, message:str = ""):
        self.timing_message = message
        return self


    def __enter__(self):
        self.start_timer_time = datetime.now()
        self.thread_manager.create_thread("timer", self.__print_timer)
        return self


    def __print_timer(self):
        if not self.thread_manager.threads['timer'] is None:
            self.process_start = datetime.now()
            while getattr(self.thread_manager.threads['timer'], "do_run", True):
                self.elapsed = (datetime.now() - self.start_timer_time).total_seconds()

                interp_color = MathUtils.interp_oklch([int("0x4f", 16), int("0xff", 16), int("0x8f", 16)], [int("0xdc", 16), int("0x14", 16), int("0x3c", 16)], self.elapsed / 10)
                self.start_timer_code = self.cmd.get_foreground_color_code(*interp_color)

                print(f"\r{self.start_timer_code}[{self.timing_message:^40}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer started at: {self.process_start.strftime("%H:%M:%S")}{self.cmd.get_reset_code()} ", end="")
                sleep(self.thread_manager.RESPONSIVNESS_UPDATE_INTERVAL)


    def __exit__(self, exc_type, exc_val, exc_tb):
        self.thread_manager.threads['timer'].do_run = False
        self.thread_manager.threads['timer'].join()
        del self.thread_manager.threads['timer']
        if not (self.settings['timer']['overwrite_fast_executions'] and self.elapsed < self.settings['timer']['fast_execution_time_threshold']):
            print(f"\r{self.start_timer_code}[{self.timing_message:^40}] ⟶ {self.elapsed:0>5.1f} sec {self.cmd.get_reset_code()}| Timer finished at: {datetime.now().strftime("%H:%M:%S")}{self.cmd.get_reset_code()}", end=f'\n')
        else:
            print(f"\r{" " * 89}", end='\r')


if __name__ == "__main__":
    w = Waiter()

    w.settings['custom']['style'] = "italic"
    
    w.log("Hello, World!")
    w.successfull("File uploaded successfully.")
    w.warning("File is very big.")
    w.error("File not found!")
    w.custom_log("This is a custom message.")

    print("\n------\n")

    for i in w.iterate(5000):
        sleep(0.001)

    print("\n------\n")

    with w("Sleep operation (0.1 seconds)"):
        sleep(0.1)
    with w("Sleep operation (0.4 seconds)"):
        sleep(0.4)
    with w("Sleep operation (0.3 seconds)"):
        sleep(0.3)
    with w("Sleep operation (9.0 seconds)"):
        sleep(9)
    with w("Sleep operation (2.0 seconds)"):
        sleep(2)
    with w("Sleep operation (3.0 seconds)"):
        sleep(3)


    w.close()
