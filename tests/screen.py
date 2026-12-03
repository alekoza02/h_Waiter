"""
A tiny terminal emulator, just enough to check what h_waiter's animated output looks like on screen.

It understands what the library emits: printable text, \\r, \\n, cursor-up (ESC[nA), erase to end of
line (ESC[K), erase to end of screen (ESC[J) and full reset (ESC c). Colours / cursor visibility are ignored.
It models a fixed-height viewport, so moving the cursor above the visible top is clamped like a real
terminal, and it wraps text written past the last column, so a line that is too wide shows up as a bug.
"""
import re

_TOKENS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1bc|.", re.S)
_CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")


class FakeScreen:
    def __init__(self, width=80, height=24):
        self.width = width
        self.height = height
        self.reset()

    def reset(self):
        self.rows = [[]]
        self.row = 0
        self.col = 0

    @property
    def _top(self):
        return max(0, len(self.rows) - self.height)

    def _ensure_row(self):
        while len(self.rows) <= self.row:
            self.rows.append([])

    def feed(self, data):
        for token in _TOKENS.findall(data):
            if token == "\x1bc":
                self.reset()
            elif token.startswith("\x1b["):
                self._csi(*_CSI.match(token).groups())
            elif token == "\r":
                self.col = 0
            elif token == "\n":
                self.row += 1
                self.col = 0
                self._ensure_row()
            else:
                self._put(token)
        return self

    def _put(self, char):
        if self.col >= self.width:  # past the last column: the terminal wraps
            self.row += 1
            self.col = 0
            self._ensure_row()
        line = self.rows[self.row]
        if len(line) <= self.col:
            line.extend(" " * (self.col - len(line) + 1))
        line[self.col] = char
        self.col += 1

    def _csi(self, params, command):
        if command == "A":
            self.row = max(self._top, self.row - int(params or 1))
        elif command == "K":
            del self.rows[self.row][self.col:]
        elif command == "J":
            del self.rows[self.row][self.col:]
            del self.rows[self.row + 1:]
        # everything else (colours, cursor visibility, ...) has no effect on the text

    def lines(self):
        """The text on screen (scrollback included), without trailing blanks."""
        lines = ["".join(row).rstrip() for row in self.rows]
        while lines and not lines[-1]:
            lines.pop()
        return lines

    def text(self):
        return "\n".join(self.lines())
