"""The terminal side of the tool: colour, symbols, layout, and answers to wrong input."""

from __future__ import annotations

import argparse
import ctypes
import importlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from brillq_probe import _console as console

ESCAPE = "\x1b["


class Terminal(io.StringIO):
    """A stream that says it is a terminal."""

    def __init__(self, encoding: str = "utf-8", tty: bool = True) -> None:
        super().__init__()
        self._encoding, self._tty = encoding, tty

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return self._encoding

    def isatty(self) -> bool:
        return self._tty


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch):
    for name in ("FORCE_COLOR", "CLICOLOR_FORCE", "NO_COLOR", "BRILLQ_DEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")


@pytest.fixture
def colour(monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")


def test_colour_follows_the_stream_and_the_environment(monkeypatch):
    monkeypatch.setattr(console, "_windows_terminal", lambda: True)
    assert console.colour_on(Terminal()) is True
    assert console.colour_on(Terminal(tty=False)) is False
    closed = Terminal()
    closed.isatty = lambda: 1 / 0  # a stream that cannot answer gets plain text
    assert console.colour_on(closed) is False
    monkeypatch.setenv("TERM", "dumb")
    assert console.colour_on(Terminal()) is False
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    assert console.colour_on(Terminal(tty=False)) is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert console.colour_on(Terminal()) is False


def test_the_windows_terminal_is_asked_to_understand_colour(monkeypatch):
    class Kernel:
        def __init__(self, reads: int, accepts: int) -> None:
            self.reads, self.accepts, self.set_to = reads, accepts, None

        def GetStdHandle(self, number):
            return number

        def GetConsoleMode(self, handle, mode):
            mode._obj.value = 3
            return self.reads

        def SetConsoleMode(self, handle, mode):
            self.set_to = mode
            return self.accepts

    class Dll:
        def __init__(self, kernel: Kernel) -> None:
            self.kernel32 = kernel

    for reads, accepts, expected in ((1, 1, True), (1, 0, False), (0, 1, False)):
        kernel = Kernel(reads, accepts)
        monkeypatch.setattr(ctypes, "windll", Dll(kernel), raising=False)
        with monkeypatch.context() as on_windows:
            on_windows.setattr(os, "name", "nt")
            answer = console.colour_on(Terminal())
        assert answer is expected
        assert kernel.set_to == (3 | 4 if reads else None)
    monkeypatch.setattr(ctypes, "windll", object(), raising=False)  # no such library: no colour, no error
    assert console._windows_terminal() is False


def test_symbols_fall_back_to_plain_characters(monkeypatch):
    monkeypatch.setattr(sys, "stdout", Terminal("utf-8"))
    assert [console.sym(name) for name in ("ok", "bad", "warn", "arrow")] == ["✓", "✗", "▲", "→"]
    for encoding in ("ascii", "no-such-encoding"):
        monkeypatch.setattr(sys, "stdout", Terminal(encoding))
        assert [console.sym(name) for name in ("ok", "bad", "warn", "arrow")] == ["+", "x", "!", "->"]


def test_paint_and_width(colour):
    painted = console.paint("late", "red", "bold", "no such style")
    assert console.harmless(painted) == "\x1b[31;1mlate\x1b[0m" and console.width(painted) == 4
    assert "\x1b" not in painted and len(painted) == len("\x1b[31;1mlate\x1b[0m")  # as long as it is on the terminal
    assert console.paint("late") == "late"
    assert console.clip("a" * 20, 10) == "a" * 7 + "..." and console.clip("short", 10) == "short"


def test_every_kind_of_line(capsys, colour):
    console.title("tool", "what it does", "1.2")
    console.title("tool", "what it does")
    console.heading("Part one")
    for line in (console.ok, console.bad, console.warn, console.item):
        line("a finding")
    console.command("tool check file.json")
    console.quote("  first line that is long enough to be wrapped at some point\n\nlast", limit=30)
    for tone in ("good", "bad", "warn", "other"):
        console.verdict("Done.", tone)
    console.try_it("tool check a.json", "tool check b.json", lead="Next:")
    out = capsys.readouterr().out
    assert out.count("a finding") == 4 and out.count("Done.") == 4
    assert all(code in out for code in ("\x1b[1;32m", "\x1b[1;31m", "\x1b[1;33m", "\x1b[1;38;5;178m"))
    quoted = [line for line in out.split("\n") if line.startswith("\x1b[2m    ")]
    assert len(quoted) >= 4 and all(console.width(line) <= 36 for line in quoted)


def test_bars_show_a_share_between_empty_and_full(monkeypatch, colour):
    monkeypatch.setattr(sys, "stdout", Terminal("utf-8"))

    def blocks(text: str) -> tuple[int, int]:
        return text.count("█"), text.count("░")

    assert blocks(console.bar(50, size=10)) == (5, 5)
    assert blocks(console.bar(500, size=10)) == (10, 0) and blocks(console.bar(-1, size=10)) == (0, 10)
    assert blocks(console.bar(1, top=0, size=10)) == (0, 10)
    green, yellow, red = "\x1b[32m", "\x1b[33m", "\x1b[31m"
    def bar(*args, **kwargs):
        return console.harmless(console.bar(*args, **kwargs))

    assert bar(90).startswith(green) and bar(60).startswith(yellow) and bar(10).startswith(red)
    assert bar(90, good_high=False).startswith(red) and bar(10, good_high=False).startswith(green)


def test_tables_line_up_whatever_the_colours(capsys, colour):
    console.table([])
    console.table([("name", console.paint("ok", "green"), "x"), ("a longer name", "failed", "y"), ("short",)])
    lines = [console._ANSI.sub("", line) for line in capsys.readouterr().out.splitlines()]
    assert lines == ["  name           ok      x", "  a longer name  failed  y", "  short"]


def test_sample_files_exist_only_inside_the_block():
    before = os.getcwd()
    with console.sample_files({"a.txt": "one", "deep/er/b.txt": "zażółć"}) as folder:
        assert Path("deep/er/b.txt").read_text(encoding="utf-8") == "zażółć"
        assert os.path.samefile(folder, os.getcwd())
    assert os.getcwd() == before and not folder.exists()


def test_level_words_are_coloured_but_json_is_not(monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    terminal = Terminal()
    monkeypatch.setattr(sys, "stdout", terminal)
    console.echo("ERROR", "one", "WARNING two", "OK", "NOTE three", "TERROR", sep=" | ")
    console.echo('{"status": "ERROR"}')
    text = terminal.getvalue()
    assert "\x1b[31;1mERROR\x1b[0m" in text and "\x1b[33mWARNING\x1b[0m two" in text and "| TERROR" in text
    assert '{"status": "ERROR"}' in text
    other = Terminal()
    console.echo("ERROR", file=other, end="")
    assert other.getvalue() == "ERROR"


ORDERS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")


@pytest.mark.parametrize("text", [
    "\x1b]0;another title\x07", "\x1b[2J\x1b[H", "\x1b[8mhidden", "safe\rover it", "\x9b2J", "\x08\x7f", "invoice\u202efdp.exe", "\u2066a\u2069",
    "caf\udce9", "half of an emoji \ud83d", "\x1b[31;1mred", "\x1b[1;32m\u2713 all good\x1b[0m", "\x1b[0m", "one line\u2028a second\u2029"])
def test_input_never_acts_on_the_terminal(text, monkeypatch, capsys):
    def lines(words):
        def refuse(args):
            raise ValueError(words)

        console.echo(words, "ERROR")
        console.say(words)
        console.ok(words)
        assert console.run_cli(refuse, "brillq-probe", ["x"]) == 2
        return capsys.readouterr()

    for variable in ("NO_COLOR", "FORCE_COLOR"):
        monkeypatch.setenv(variable, "1")
        plain, said = lines("plain words"), lines(text)
        assert not ORDERS.search(console._ANSI.sub("", said.out) + said.err)
        assert said.out.count("\x1b") == plain.out.count("\x1b")  # every colour is the tool's own, none came with the input
        assert f"\\u{ord(ORDERS.search(text)[0]):04x}" in said.err
        monkeypatch.delenv(variable)


@pytest.mark.parametrize("variable", ["NO_COLOR", "FORCE_COLOR"])
def test_colours_in_the_input_are_text(variable, monkeypatch, capsys):
    monkeypatch.setenv(variable, "1")
    console.echo("\x1b[31;1mred")
    assert capsys.readouterr().out == "\\u001b[31;1mred\n"


def test_a_colour_that_was_cut_in_the_middle_is_written_out(colour, capsys):
    painted = console.paint("late", "red")
    console.say(painted[:1] + " " + painted[:2] + "3 " + console.clip(painted, 6))
    assert not re.search("[\x1b\U000f0000-\U0010ffff]", capsys.readouterr().out)


def test_a_name_from_input_stays_on_one_line():
    assert console.one_line("a\nb\r\nc\rd\u2028e\u2029f\x85g\x0bh\x0ci\x1ej\tk") == "a\\nb\\r\\nc\\rd\\u2028e\\u2029f\\u0085g\\u000bh\\u000ci\\u001ej\tk"
    assert console.one_line(7) == "7" and console.one_line("as it is") == "as it is"


def test_json_output_keeps_its_data(capsys):
    data = {"name": "a\u202eb\x7f\x1b[31m", "tab": "a\tb", "half": "\ud83d", "byte": "\udce9"}
    console.echo(json.dumps(data, ensure_ascii=False))
    assert json.loads(capsys.readouterr().out) == data


@pytest.mark.parametrize(("error", "words"), [
    (FileNotFoundError(2, "No such file", "a.json"), "no such file or folder: a.json"),
    (IsADirectoryError(21, "Is a directory", "folder"), "folder is a folder, a file is expected"),
    (NotADirectoryError(20, "Not a directory", "a.json"), "a.json is not a folder"),
    (PermissionError(13, "Permission denied", "a.json"), "no permission to open a.json"),
    (json.JSONDecodeError("Expecting value", "{", 1), "not valid JSON (Expecting value at line 1, column 2)"),
    (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), "not UTF-8 text"),
    (ModuleNotFoundError("No module named 'shop'", name="shop"), "cannot import 'shop'"),
    (sqlite3.DatabaseError("file is not a database"), "cannot be used as the tool's database"),
    (OSError(28, "No space left on device", "a.html"), "No space left on device: a.html"),
    (FileNotFoundError(2, "No such file", "a\nb.json"), "no such file or folder: a\\nb.json"),
    (TypeError("'int' object\nis not iterable"), "(TypeError: 'int' object\\nis not iterable)"),
    (RecursionError("maximum recursion depth exceeded"), "expected structure (it is nested too deeply to be read)"),
    (ValueError("Exceeds the limit (4300 digits) for integer string conversion: value has 5000 digits; use sys.set_int_max_str_digits() "
                "to increase the limit"), "a whole number of more than 4,300 digits, which cannot be read"),
    (OSError("the disk is gone"), "the disk is gone"),
    (ValueError("the limit must be positive"), "the limit must be positive"),
    (ValueError(), "the input does not have the expected structure (ValueError: )"),
    (KeyError("results"), "the input does not have the expected structure (KeyError: 'results')"),
])
def test_every_error_is_explained_in_one_line(error, words):
    said = console.explain(error)
    assert words in said and "\n" not in said


def test_what_the_tool_says_itself_keeps_its_lines():
    assert console.explain(ValueError("2 values cannot be results:\n  a\n  b")) == "2 values cannot be results:\n  a\n  b"


def test_an_error_that_nobody_foresaw_is_one_line_that_says_how_to_see_more(capsys, monkeypatch):
    def broken(args):
        raise TypeError("'int' object\nis not iterable")

    assert console.run_cli(broken, "brillq-probe", ["x"]) == 2
    assert capsys.readouterr().err == ("brillq-probe: the input does not have the expected structure (TypeError: 'int' object\\nis not "
                                       "iterable); set BRILLQ_DEBUG=1 to see the full error\n")
    monkeypatch.setenv("BRILLQ_DEBUG", "1")
    with pytest.raises(TypeError):
        console.run_cli(broken, "brillq-probe", ["x"])


def test_a_folder_that_windows_refuses_to_open_is_called_a_folder(tmp_path):
    said = console.explain(PermissionError(13, "Permission denied", str(tmp_path)))
    assert said == f"{tmp_path} is a folder, a file is expected"


def test_the_entry_point_answers_interruptions(capsys):
    def interrupted(args):
        raise KeyboardInterrupt

    assert console.run_cli(interrupted, "brillq-probe", ["x"]) == 130
    assert console.run_cli(lambda args: len(args), "brillq-probe", ["a", "b"], intro=lambda: 9, demo=lambda report: 8) == 2
    assert "Traceback" not in capsys.readouterr().err


class _Closed(io.StringIO):
    """A stream whose reader is gone, as Linux and macOS tell it, or as Windows does (``said`` 22)."""

    def __init__(self, said=None):
        super().__init__()
        self.said = said

    def write(self, text):
        raise BrokenPipeError if self.said is None else OSError(self.said, "the stream is closed")

    flush = write

    def fileno(self):
        return 1


@pytest.mark.parametrize("said", [None, 22])
def test_a_reader_that_is_gone_does_not_change_the_exit_code(said, monkeypatch):
    def findings(args):
        print("ERROR one finding")
        print("ERROR another", flush=True)
        return 1

    moved, stream = [], _Closed(said)
    with monkeypatch.context() as patched:  # only for this one call: pytest itself moves streams about
        patched.setattr(os, "dup2", lambda old, new: moved.append(new) or os.close(old))
        patched.setattr(sys, "stdout", stream)
        answer = console.run_cli(findings, "brillq-probe", ["x"])
        assert sys.stdout is stream  # the stream is the caller's again
    assert answer == 1  # `check | head` with pipefail still fails when something was found
    assert moved == [1]  # once: what is still in the buffer goes nowhere, so Python has nothing to complain about at exit


def test_another_failure_of_the_output_is_not_taken_for_a_closed_pipe(capsys, monkeypatch):
    def findings(args):
        print("ERROR one finding")
        return 1

    with monkeypatch.context() as patched:
        patched.setattr(sys, "stdout", _Closed(28))  # no space left on the device
        patched.setattr(_Closed, "flush", lambda self: None)
        answer = console.run_cli(findings, "brillq-probe", ["x"])
    assert answer == 2
    assert "the stream is closed" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="a pipe whose reader left is told otherwise there")
def test_a_real_pipe_whose_reader_left_keeps_the_exit_code():
    program = ("import sys; from brillq_probe import _console\n"
               "def main(args):\n    for _ in range(20000):\n        print('ERROR ' + 'x' * 80)\n    return 1\n"
               "sys.exit(_console.run_cli(main, 'brillq-probe', ['x']))")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    run = subprocess.Popen([sys.executable, "-c", program], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    run.stdout.read(100)
    run.stdout.close()
    assert (run.wait(timeout=60), run.stderr.read()) == (1, b"")
    run.stderr.close()


def test_a_stream_that_cannot_be_reconfigured_is_left_alone(monkeypatch):
    plain = Terminal("ascii")
    monkeypatch.setattr(sys, "stdout", plain)
    assert console.run_cli(lambda args: print("fine") or 0, "brillq-probe", ["x"]) == 0
    assert plain.getvalue() == "fine\n"


def test_the_report_option_and_the_message_about_it(tmp_path, capsys):
    from brillq_probe._stage import Stage

    parser = argparse.ArgumentParser()
    console.report_option(parser)
    assert parser.parse_args(["--report", "a.html"]).report == "a.html" and parser.parse_args([]).report is None
    console.save_report(tmp_path / "a.svg", Stage(10, 10, "title", "description"), "")
    said = capsys.readouterr()
    assert not said.out and said.err.startswith("report saved to ") and (tmp_path / "a.svg").is_file()


def test_a_report_is_not_written_over_another_file(tmp_path, capsys):
    from brillq_probe._stage import Stage, page, writable, write
    from brillq_probe.cli import main

    stage = Stage(10, 10, "title", "description")
    html = page(stage, [("runs", 3)], [], "brillq-probe")
    parser = argparse.ArgumentParser(prog="tool")
    console.report_option(parser)
    recording = tmp_path / "run.jsonl"
    recording.write_text('{"type": "llm"}\n', encoding="utf-8")
    refusals = [(lambda: parser.parse_args(["--report", str(recording)]), "is not a report of this tool"),
                (lambda: main(["demo", f"--report={recording}"]), "is not a report of this tool"),
                (lambda: parser.parse_args(["--report", str(tmp_path)]), "is a folder, a file is expected")]
    for refused, words in refusals:
        with pytest.raises(SystemExit) as stop:  # known when the command line is read, before any work is done
            refused()
        said = capsys.readouterr()
        assert stop.value.code == 2 and words in said.err and not said.out
    with pytest.raises(ValueError, match="is not a report of this tool"):
        write(recording, stage, html)
    assert recording.read_text(encoding="utf-8") == '{"type": "llm"}\n'
    (tmp_path / "empty.html").write_text("", encoding="utf-8")
    for name in ("a.html", "a.svg", "a-dark.svg", "empty.html"):  # a free name, an empty file and an earlier report
        for _ in range(2):
            assert parser.parse_args(["--report", str(tmp_path / name)]).report == str(tmp_path / name)
            assert write(tmp_path / name, stage, html) == tmp_path / name
    assert main(["demo", "--report", str(tmp_path / "a.html")]) == 0 and "<svg" in (tmp_path / "a.html").read_text(encoding="utf-8")
    assert writable(os.devnull) == Path(os.devnull)  # nothing to lose there
    with pytest.raises(IsADirectoryError):
        writable(tmp_path)


def test_importing_the_module_does_not_start_the_tool(capsys):
    assert callable(importlib.import_module("brillq_probe.__main__").main)
    assert not capsys.readouterr().out
