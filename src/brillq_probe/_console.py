"""Terminal output shared by the commands of this tool.

Colour and symbols when the terminal can show them, plain text in pipes and
files (NO_COLOR turns colour off, FORCE_COLOR turns it on). Also the visual
report option, and the entry wrapper: a welcome screen when no command is given,
the built-in demo, and one line instead of a traceback when the input is wrong.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import sys
import tempfile
import textwrap
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from ._stage import Stage

ACCENT = "gold"
SITE = "https://brillq.today"
_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34",
          "magenta": "35", "cyan": "36", "gold": "38;5;178"}
_SYMBOLS = {"ok": ("✓", "+"), "bad": ("✗", "x"), "warn": ("▲", "!"), "dot": ("•", "*"),
            "arrow": ("→", "->"), "full": ("█", "#"), "empty": ("░", "."), "rule": ("─", "-")}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_STYLE = "|".join(sorted(["0", *_CODES.values()], key=len, reverse=True))
# What a terminal obeys instead of showing (control characters, and marks that turn the reading direction), and half of a
# surrogate pair, which stands for a byte that is not UTF-8 or for half of an emoji and cannot be written at all.
_ORDERS = re.compile(rf"(\x1b\[(?:{_STYLE})(?:;(?:{_STYLE}))*m)|[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_LEVELS = [
    (re.compile(r"(?<![A-Za-z])(ERROR|FAILED|FAIL|REJECTED|DENY|DENIED|CRITICAL|INVALID)(?![A-Za-z])"), ("red", "bold")),
    (re.compile(r"(?<![A-Za-z])(WARNING|WARN|ASK|RELOCATED|MERGED|UNKNOWN)(?![A-Za-z])"), ("yellow",)),
    (re.compile(r"(?<![A-Za-z])(OK|PASS|PASSED|VERIFIED|ALLOW|ALLOWED|VALID)(?![A-Za-z])"), ("green",)),
    (re.compile(r"(?<![A-Za-z])(INFO|NOTE)(?![A-Za-z])"), ("cyan",)),
]


def _windows_terminal() -> bool:
    try:
        import ctypes

        kernel = getattr(ctypes, "windll").kernel32  # noqa: B009  (only there on Windows, so type checkers elsewhere reject it)
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def colour_on(stream: TextIO | None = None) -> bool:
    """Whether to write colour to the stream (standard output by default)."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR") or os.environ.get("CLICOLOR_FORCE"):
        return True
    stream = sys.stdout if stream is None else stream
    try:
        if not stream.isatty() or os.environ.get("TERM") == "dumb":
            return False
    except Exception:
        return False
    return _windows_terminal() if os.name == "nt" else True


def sym(name: str) -> str:
    """A symbol the output encoding can show, or its plain replacement."""
    fancy, plain = _SYMBOLS[name]
    try:
        fancy.encode(getattr(sys.stdout, "encoding", None) or "ascii")
    except (UnicodeEncodeError, LookupError):
        return plain
    return fancy


def paint(text: object, *styles: str) -> str:
    codes = [_CODES[style] for style in styles if style in _CODES]
    if not codes or not colour_on():
        return str(text)
    return f"\x1b[{';'.join(codes)}m{text}\x1b[0m"


def width(text: str) -> int:
    """Length of the text as shown, without colour codes."""
    return len(_ANSI.sub("", text))


def clip(text: str, limit: int = 90) -> str:
    """The text, shortened with three dots when it is longer than the limit."""
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def harmless(text: str) -> str:
    """The text with everything that a terminal would obey written out (an escape character as \\u001b), so that
    input can never move the cursor, change the window, hide words or stop the output. The colours of this module stay."""
    colours = colour_on()
    return _ORDERS.sub(lambda found: found[0] if found[1] and colours else f"\\u{ord(found[0][0]):04x}{found[0][1:]}", text)


def say(text: object = "") -> None:
    print(harmless(str(text)))


def title(name: str, tagline: str, label: str = "") -> None:
    say(paint(name, "bold", ACCENT) + (f"  {paint(label, 'dim')}" if label else ""))
    say(tagline)
    say(paint(sym("rule") * 72, "dim"))


def heading(text: str) -> None:
    say()
    say(paint(text, "bold"))


def ok(text: str) -> None:
    say(f"  {paint(sym('ok'), 'green', 'bold')} {text}")


def bad(text: str) -> None:
    say(f"  {paint(sym('bad'), 'red', 'bold')} {text}")


def warn(text: str) -> None:
    say(f"  {paint(sym('warn'), 'yellow')} {text}")


def item(text: str) -> None:
    say(f"  {paint(sym('dot'), 'dim')} {text}")


def quote(text: str, style: str = "dim", limit: int = 84) -> None:
    """Show sample input, indented and set apart from the tool's own words; long lines are wrapped."""
    for line in text.splitlines():
        lead = " " * (len(line) - len(line.lstrip(" ")))
        pieces = textwrap.wrap(line, limit, subsequent_indent=lead + "  ", break_long_words=False,
                               break_on_hyphens=False) or [""]
        for piece in pieces:
            say(paint(f"    {piece}", style))


def bar(value: float, top: float = 100.0, size: int = 24, good_high: bool = True) -> str:
    """A bar for a score: green when good, yellow in between, red when bad."""
    share = 0.0 if top <= 0 else max(0.0, min(1.0, value / top))
    filled = round(share * size)
    quality = share if good_high else 1 - share
    colour = "green" if quality >= 0.8 else "yellow" if quality >= 0.5 else "red"
    return paint(sym("full") * filled, colour) + paint(sym("empty") * (size - filled), "dim")


def table(rows: Sequence[Sequence[object]], indent: int = 2) -> None:
    """Print rows in aligned columns (colour codes do not count toward the width)."""
    cells = [[str(c) for c in row] for row in rows]
    if not cells:
        return
    sizes = [max(width(row[i]) for row in cells if i < len(row)) for i in range(max(len(r) for r in cells))]
    for row in cells:
        padded = [cell + " " * (sizes[i] - width(cell)) for i, cell in enumerate(row)]
        say(" " * indent + "  ".join(padded).rstrip())


def command(text: str) -> None:
    """Show the command whose output follows."""
    say(f"  {paint('$', 'dim')} {paint(text, 'bold')}")


@contextlib.contextmanager
def sample_files(files: dict[str, str]) -> Iterator[Path]:
    """Write sample files to a temporary folder and work inside it until the block ends."""
    before = os.getcwd()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for name, text in files.items():
            path = Path(folder, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        os.chdir(folder)
        try:
            yield Path(folder)
        finally:
            os.chdir(before)


def verdict(text: str, tone: str = "good") -> None:
    colour = {"good": "green", "bad": "red", "warn": "yellow"}.get(tone, ACCENT)
    say()
    say(paint(text, "bold", colour))


def try_it(*commands: str, lead: str = "Try it on your own project:") -> None:
    say()
    say(paint(lead, "bold"))
    for command in commands:
        say(f"  {paint('$', 'dim')} {command}")


def welcome(name: str, version: str, tagline: str, commands: Sequence[tuple[str, str]]) -> int:
    """The screen shown when the tool is started without a command."""
    say(paint(name, "bold", ACCENT) + " " + paint(version, "dim"))
    say(tagline)
    say()
    table([(paint(command, "bold"), paint(what, "dim")) for command, what in commands])
    say()
    say(paint(SITE, "dim"))
    return 0


def _painted(styles: Sequence[str], found: re.Match[str]) -> str:
    return paint(found.group(0), *styles)


def echo(*values: object, sep: str = " ", end: str = "\n", file: TextIO | None = None, flush: bool = False) -> None:
    """``print`` that colours level words (ERROR, WARNING, OK ...) on a terminal. JSON is left alone."""
    text = harmless(sep.join(str(v) for v in values))
    if file in (None, sys.stdout) and colour_on() and not (text.lstrip()[:1] in "{[" and text.rstrip()[-1:] in "}]"):
        for pattern, styles in _LEVELS:
            text = pattern.sub(partial(_painted, styles), text)
    print(text, end=end, file=file, flush=flush)


def report_option(parser: argparse.ArgumentParser) -> None:
    """Add ``--report FILE`` to a command."""
    parser.add_argument("--report", metavar="FILE",
                        help="save the result as a visual report: .html, or .svg for the picture alone "
                             "(dark when the name ends in dark)")


def save_report(target: str | Path, stage: Stage, html: str) -> None:
    """Write the report and say where it is, on standard error so that JSON output stays clean."""
    from ._stage import write

    echo(f"report saved to {write(target, stage, html)}", file=sys.stderr)


def explain(error: BaseException) -> str:
    """One line a person can act on, for the errors that wrong input causes."""
    name = getattr(error, "filename", None)
    if isinstance(error, FileNotFoundError):
        return f"no such file or folder: {name}"
    if isinstance(error, IsADirectoryError) or (isinstance(error, PermissionError) and name and os.path.isdir(name)):
        return f"{name} is a folder, a file is expected"  # Windows calls it a missing permission
    if isinstance(error, NotADirectoryError):
        return f"{name} is not a folder"
    if isinstance(error, PermissionError):
        return f"no permission to open {name}"
    if isinstance(error, json.JSONDecodeError):
        return f"the input is not valid JSON ({error.msg} at line {error.lineno}, column {error.colno})"
    if isinstance(error, UnicodeDecodeError):
        return "the input is not UTF-8 text (a binary file, or text in another encoding)"
    if isinstance(error, ModuleNotFoundError):
        return f"cannot import {error.name!r}; give module:function for code that Python can import from this folder"
    if type(error).__module__ == "sqlite3":
        return f"this file cannot be used as the tool's database ({error})"
    if isinstance(error, OSError):
        return f"{error.strerror or error}" + (f": {name}" if name else "")
    if isinstance(error, ValueError) and str(error):
        return str(error)
    return f"the input does not have the expected structure ({type(error).__name__}: {error})"


class _Lasting:
    """Standard output that goes on when its reader is gone, as after ``| head``. What is written from then on goes
    nowhere, and the command still ends with the exit code of what it found."""

    def __init__(self, stream: Any) -> None:
        self._stream, self._gone = stream, False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def _try(self, write: Callable[[], Any]) -> None:
        if self._gone:
            return
        try:
            write()
        except OSError as error:
            if not isinstance(error, BrokenPipeError) and error.errno != errno.EINVAL:  # EINVAL is what Windows says
                raise
            self._gone = True
            with contextlib.suppress(Exception):  # what is still in the buffer goes nowhere too, also when Python exits
                os.dup2(os.open(os.devnull, os.O_WRONLY), self._stream.fileno())

    def write(self, text: str) -> int:
        self._try(lambda: self._stream.write(text))
        return len(text)

    def flush(self) -> None:
        self._try(self._stream.flush)


def run_cli(main: Callable[[list[str]], int], prog: str, argv: Sequence[str] | None = None,
            intro: Callable[[], int] | None = None, demo: Callable[[str | None], int] | None = None) -> int:
    """Run a command line entry point and answer bad input with a message instead of a traceback."""
    args = list(sys.argv[1:] if argv is None else argv)
    out = sys.stdout
    debug = prog.split("-")[0].upper() + "_DEBUG"
    stream: Any
    for stream in (sys.stdout, sys.stderr):  # a character the output cannot show becomes "?", never an error
        with contextlib.suppress(Exception):
            if "utf" not in (getattr(stream, "encoding", "") or "").lower():
                stream.reconfigure(errors="replace")
    try:
        sys.stdout = _Lasting(out)
        if not args and intro is not None:
            return intro()
        if args[:1] == ["demo"] and demo is not None:
            parser = argparse.ArgumentParser(prog=f"{prog} demo", description="A short tour on built-in sample data, no setup needed.")
            report_option(parser)
            report = parser.parse_args(args[1:]).report
            return demo(os.path.abspath(report) if report else None)
        return main(args)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    except Exception as error:
        if os.environ.get(debug):
            raise
        message = explain(error)
        echo(f"{prog}: {message}", file=sys.stderr)
        if message.startswith("the input does not have the expected structure"):
            print(f"{prog}: set {debug}=1 to see the full error", file=sys.stderr)
        return 2
    finally:
        with contextlib.suppress(Exception):  # a reader that is gone is met here and not when Python exits
            sys.stdout.flush()
        sys.stdout = out
