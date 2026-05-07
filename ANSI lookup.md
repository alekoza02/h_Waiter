# Relative movement
- $\textcolor{#dc143c}{\text{X}}$ `\033[NA` $\to$ Move cursor up N lines
- $\textcolor{#dc143c}{\text{X}}$ `\033[NB` $\to$ Move cursor down N lines
- $\textcolor{#dc143c}{\text{X}}$ `\033[NC` $\to$ Move cursor right N columns
- $\textcolor{#dc143c}{\text{X}}$ `\033[ND` $\to$ Move cursor left N columns
- $\textcolor{#dc143c}{\text{X}}$ `\033[NE` $\to$ Move to beginning of line, N lines down
- $\textcolor{#dc143c}{\text{X}}$ `\033[NF` $\to$ Move to beginning of line, N lines up

# Absolute movement
- $\textcolor{#dc143c}{\text{X}}$ `\033[NH` $\to$ Move to row N, column 1 (top = row 1)
- $\textcolor{#dc143c}{\text{X}}$ `\033[NG` $\to$ Move to column N on current line
- $\textcolor{#dc143c}{\text{X}}$ `\033[R;CH` $\to$ Move to row R, column C

# Save / Update position
- $\textcolor{#dc143c}{\text{X}}$ `\033[s` $\to$ Save current cursor position
- $\textcolor{#dc143c}{\text{X}}$ `\033[u` $\to$ Restore cursor to saved position

# Elimination
- $\textcolor{#4fbf8f}{\checkmark}$ `\033[K` $\to$ Erase from cursor to end of line
- $\textcolor{#dc143c}{\text{X}}$ `\033[1K` $\to$ Erase from cursor to start of line
- $\textcolor{#dc143c}{\text{X}}$ `\033[2K` $\to$ Erase entire current line
- $\textcolor{#dc143c}{\text{X}}$ `\033[J` $\to$ Erase from cursor to end of screen
- $\textcolor{#dc143c}{\text{X}}$ `\033[1J` $\to$ Erase from cursor to top of screen
- $\textcolor{#dc143c}{\text{X}}$ `\033[2J` $\to$ Erase entire screen
- $\textcolor{#dc143c}{\text{X}}$ `\033[3J` $\to$ Erase screen + scrollback buffer

# Aesthetic
- $\textcolor{#4fbf8f}{\checkmark}$ `\033[?25l` $\to$ Hide cursor
- $\textcolor{#4fbf8f}{\checkmark}$ `\033[?25h` $\to$ Show cursor

# Future message structure
[save flag][line offset][indentation][message][terminator]

- Save flag $\to$ `1` = Save, `0` = Print & Forget
- Line offset $\to$ Tells how many lines below the last saved position write the message
- Indentation $\to$ Default = `""`, Advised = `"\t" * N`
- Message $\to$ Chars to write, with no terminator
- Terminator $\to$ Available and recognized: `""`, `"\n"` and `"\r"`