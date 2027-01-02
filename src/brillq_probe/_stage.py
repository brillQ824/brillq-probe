"""Hand-drawn pictures of results, as animated SVG and as a self-contained HTML report.

A ``Stage`` is a sheet of paper: strokes, highlighter, handwriting and threads are drawn
on it from the real result. The same picture goes into the report and, with a fixed
theme, into a standalone SVG file. No scripts, no network, no dependencies. The drawing
is the same for the same result: the wobble of the lines comes from a fixed seed.
"""

from __future__ import annotations

import base64
import errno
import math
import random
import re
import stat
from collections.abc import Iterable, Sequence
from html import escape
from importlib import resources
from itertools import pairwise
from pathlib import Path

SITE = "https://brillq.today"
Point = tuple[float, float]

_LIGHT = {"paper": "#fdfcf8", "card": "#ffffff", "ink": "#2a2f35", "soft": "#6b7178", "faint": "#d9d6cb",
          "gold": "#c9971c", "goldtext": "#8a6410", "mark": "#f7dd83", "red": "#c23b2a", "redwash": "#f6d5cf",
          "green": "#2f7a57", "greenwash": "#d3e9dc"}
_DARK = {"paper": "#1d2125", "card": "#262b30", "ink": "#f3f0e7", "soft": "#a3a9af", "faint": "#454b52",
         "gold": "#e6bd4c", "goldtext": "#ecc963", "mark": "#6d5417", "red": "#ff8271", "redwash": "#58302b",
         "green": "#79cfa3", "greenwash": "#254637"}
_FONTS = {"title": "'bq-title',Poppins,'Segoe UI',system-ui,sans-serif",
          "hand": "'bq-hand',Caveat,'Segoe Print','Bradley Hand',cursive",
          "mono": "'bq-mono','JetBrains Mono',ui-monospace,Menlo,Consolas,monospace"}
_UNPRINTABLE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff]")
# Advance widths of the printable ASCII characters, in hundredths of the font size.
_WIDTHS = {
    "hand": [24, 21, 24, 56, 45, 60, 56, 12, 33, 33, 36, 45, 20, 33, 20, 33, 45, 45, 45, 45, 45, 43, 47, 45, 45, 44,
             20, 20, 45, 45, 45, 37, 64, 51, 52, 48, 59, 53, 47, 49, 57, 41, 32, 51, 43, 73, 62, 50, 47, 49, 54, 50,
             46, 48, 49, 72, 52, 50, 52, 33, 33, 33, 45, 45, 35, 45, 44, 36, 40, 33, 30, 36, 47, 20, 21, 37, 18, 57,
             46, 36, 38, 38, 36, 35, 33, 37, 33, 52, 34, 34, 32, 33, 33, 33, 45],
    "title": [24, 35, 36, 89, 65, 83, 78, 20, 48, 48, 52, 67, 25, 58, 26, 49, 65, 36, 57, 60, 66, 64, 64, 55, 64, 63,
              26, 32, 58, 74, 57, 54, 105, 72, 64, 77, 72, 53, 53, 77, 72, 28, 57, 66, 46, 90, 74, 78, 61, 79, 64, 61,
              58, 70, 71, 102, 69, 64, 58, 50, 76, 50, 68, 79, 27, 68, 68, 60, 68, 62, 34, 68, 66, 28, 28, 58, 28,
              105, 66, 64, 68, 68, 40, 55, 39, 66, 60, 84, 54, 60, 48, 51, 31, 51, 59],
}


def text_width(text: str, size: float, font: str = "title") -> float:
    """How wide the text is when drawn, close enough to lay out boxes around it."""
    table = _WIDTHS.get(font)
    if table is None:
        return len(text) * size * 0.6
    return sum(table[ord(c) - 32] if 32 <= ord(c) < 127 else 62 for c in text) * size / 100


def fit(text: str, limit: float, size: float, font: str = "title") -> str:
    """The text on one line, cut with an ellipsis when it is wider than the limit."""
    text = " ".join(text.split())
    if text_width(text, size, font) <= limit:
        return text
    kept, beyond = 0, len(text)  # so many characters fit together with the ellipsis, and so many do not
    while beyond - kept > 1:
        middle = (kept + beyond) // 2
        if text_width(text[:middle] + "…", size, font) <= limit:
            kept = middle
        else:
            beyond = middle
    return text[:kept].rstrip() + "…"


def wrap(text: str, limit: float, size: float, font: str = "title", lines: int = 3) -> list[str]:
    """The text broken into lines no wider than the limit; what does not fit ends with an ellipsis."""
    rows: list[str] = []
    row = ""
    words = text.split()
    for number, word in enumerate(words):
        joined = f"{row} {word}".strip()
        if row and text_width(joined, size, font) > limit:
            if len(rows) == lines - 1:
                rows.append(fit(" ".join([row, *words[number:]]), limit, size, font))
                return rows
            rows.append(fit(row, limit, size, font))
            row = word
        else:
            row = joined
    return [*rows, fit(row, limit, size, font)] if row else rows


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


class Stage:
    """A sheet to draw a result on. Coordinates are pixels from the top left corner.

    Colours are names: ink, soft, faint, gold, goldtext, mark, red, redwash, green, greenwash, card, paper.
    ``at`` is the moment, in seconds, at which an element appears.
    """

    def __init__(self, width: int, height: int, title: str, description: str) -> None:
        self.width, self.height = width, height
        self.title, self.description = title, description
        self._parts: list[str] = []
        self._random = random.Random(824)

    # strokes

    def _wobble(self, amount: float) -> float:
        return self._random.uniform(-amount, amount)

    def path(self, d: str, colour: str = "ink", width: float = 2, at: float = 0, takes: float = 0.6,
             fill: str = "none", dashed: str = "") -> None:
        """A path in SVG syntax. It draws itself, or fades in when it is filled or dashed."""
        paint = f'fill="{"none" if fill == "none" else f"var(--{fill})"}" stroke="var(--{colour})" stroke-width="{_number(width)}"'
        if dashed or fill != "none":
            extra = f' stroke-dasharray="{dashed}"' if dashed else ""
            self._parts.append(f'<path class="f" style="{self._delay(at)}" d="{d}" {paint}{extra}/>')
        else:
            self._parts.append(f'<path class="d" pathLength="1" style="{self._delay(at)};animation-duration:{_number(takes)}s" d="{d}" {paint}/>')

    @staticmethod
    def _delay(at: float) -> str:
        return f"animation-delay:{at:.2f}s"

    def line(self, start: Point, end: Point, colour: str = "ink", width: float = 2, at: float = 0,
             takes: float = 0.5, twice: bool = False, dashed: str = "") -> None:
        """A line as a hand draws it: slightly bent; ``twice`` goes over it a second time."""
        for _ in range(2 if twice else 1):
            length = math.dist(start, end)
            loose = min(3.0, 0.6 + length / 160)
            middle = ((start[0] + end[0]) / 2 + self._wobble(loose), (start[1] + end[1]) / 2 + self._wobble(loose))
            points = [(x + self._wobble(loose / 2), y + self._wobble(loose / 2)) for x, y in (start, end)]
            self.path(f"M{_number(points[0][0])} {_number(points[0][1])}Q{_number(middle[0])} {_number(middle[1])} "
                      f"{_number(points[1][0])} {_number(points[1][1])}", colour, width, at, takes, dashed=dashed)

    def curve(self, points: Sequence[Point], colour: str = "ink", width: float = 2, at: float = 0,
              takes: float = 1.2, dashed: str = "") -> None:
        """A line through measured points, drawn exactly: data does not wobble."""
        d = "M" + "L".join(f"{_number(x)} {_number(y)}" for x, y in points)
        self.path(d, colour, width, at, takes, dashed=dashed)

    def area(self, points: Sequence[Point], colour: str, at: float = 0) -> None:
        d = "M" + "L".join(f"{_number(x)} {_number(y)}" for x, y in points) + "Z"
        self._parts.append(f'<path class="f" style="{self._delay(at)}" d="{d}" fill="var(--{colour})"/>')

    def box(self, x: float, y: float, width: float, height: float, colour: str = "ink", fill: str = "card",
            stroke: float = 1.8, at: float = 0) -> None:
        """A box with sketched edges that run a little past the corners."""
        if fill != "none":
            self._parts.append(f'<rect class="f" style="{self._delay(at)}" x="{_number(x)}" y="{_number(y)}" '
                               f'width="{_number(width)}" height="{_number(height)}" fill="var(--{fill})"/>')
        over = min(4.0, width / 20, height / 5)
        for start, end in (((x - over, y), (x + width + over, y)), ((x + width, y - over), (x + width, y + height + over)),
                           ((x + width + over, y + height), (x - over, y + height)), ((x, y + height + over), (x, y - over))):
            self.line(start, end, colour, stroke, at, 0.4)

    def ring(self, centre: Point, radius: float, colour: str = "ink", width: float = 2, at: float = 0,
             share: float = 1.0, takes: float = 0.7) -> None:
        """A circle, or the part of it that ``share`` gives, clockwise from the top."""
        share = max(0.0, min(share, 1.0))
        x, y = centre
        if share <= 0:
            return
        if share > 0.999:
            self.path(f"M{_number(x)} {_number(y - radius)}a{_number(radius)} {_number(radius)} 0 1 1 0 {_number(2 * radius)}"
                      f"a{_number(radius)} {_number(radius)} 0 1 1 0 {_number(-2 * radius)}", colour, width, at, takes)
            return
        angle = 2 * math.pi * share
        end = (x + radius * math.sin(angle), y - radius * math.cos(angle))
        self.path(f"M{_number(x)} {_number(y - radius)}A{_number(radius)} {_number(radius)} 0 {int(share > 0.5)} 1 "
                  f"{_number(end[0])} {_number(end[1])}", colour, width, at, takes)

    def dot(self, centre: Point, radius: float, colour: str = "ink", at: float = 0, outline: str = "") -> None:
        edge = f' stroke="var(--{outline})" stroke-width="2"' if outline else ""
        self._parts.append(f'<circle class="f" style="{self._delay(at)}" cx="{_number(centre[0])}" cy="{_number(centre[1])}" '
                           f'r="{_number(radius)}" fill="var(--{colour})"{edge}/>')

    def loop(self, x: float, y: float, width: float, height: float, colour: str = "red", at: float = 0) -> None:
        """A pen loop around something that matters."""
        cx, cy, rx, ry = x + width / 2, y + height / 2, width / 2, height / 2
        points = []
        for step in range(27):
            angle = -2.2 + step * 2 * math.pi / 24
            grow = 1 + step * 0.0035 + self._wobble(0.012)
            points.append((cx + rx * grow * math.cos(angle), cy + ry * grow * math.sin(angle)))
        self.path(self._smooth(points), colour, 2.6, at, 0.8)

    @staticmethod
    def _smooth(points: Sequence[Point]) -> str:
        d = f"M{_number(points[0][0])} {_number(points[0][1])}"
        for here, following in pairwise(points[1:]):
            d += (f"Q{_number(here[0])} {_number(here[1])} {_number((here[0] + following[0]) / 2)} "
                  f"{_number((here[1] + following[1]) / 2)}")
        return d + f"L{_number(points[-1][0])} {_number(points[-1][1])}"

    def tick(self, x: float, y: float, size: float = 14, colour: str = "gold", at: float = 0) -> None:
        self.path(f"M{_number(x)} {_number(y)}l{_number(size * 0.35)} {_number(size * 0.42)}"
                  f"q{_number(size * 0.3)} {_number(-size * 0.75)} {_number(size * 0.8)} {_number(-size)}", colour, size / 4.6, at, 0.35)

    def cross(self, x: float, y: float, size: float = 14, colour: str = "red", at: float = 0) -> None:
        half = size / 2
        self.line((x - half, y - half), (x + half, y + half), colour, size / 4.6, at, 0.2)
        self.line((x + half, y - half), (x - half, y + half), colour, size / 4.6, at + 0.15, 0.2)

    def highlight(self, x: float, y: float, width: float, height: float, colour: str = "mark", at: float = 0) -> None:
        """A stroke of a highlighter, drawn from left to right behind what follows."""
        middle = y + height / 2
        x, width = x + height / 3, max(1.0, width - height / 1.5)
        self.path(f"M{_number(x)} {_number(middle + 1)}Q{_number(x + width / 2)} {_number(middle - 2)} "
                  f"{_number(x + width)} {_number(middle)}", colour, height, at, 0.5)

    def hatch(self, x: float, y: float, width: float, height: float, colour: str = "red", at: float = 0, gap: float = 11) -> None:
        """Slanted strokes that mark an area as gone or spoiled."""
        d = ""
        offset = gap
        while offset < width + height:
            x1, y1 = x + min(offset, width), y + max(0.0, offset - width)
            x2, y2 = x + max(0.0, offset - height), y + min(offset, height)
            d += f"M{_number(x1)} {_number(y1)}L{_number(x2)} {_number(y2)}"
            offset += gap
        self._parts.append(f'<path class="f" style="{self._delay(at)}" d="{d}" fill="none" stroke="var(--{colour})" '
                           'stroke-width="1.1" opacity=".5"/>')

    # threads

    def thread(self, start: Point, end: Point, colour: str = "gold", width: float = 2.4, at: float = 0,
               broken: float = 0.0, pulse: bool = True, bend: float = 0.5) -> Point:
        """A thread from one item to its source or destination. ``broken`` is the share of the way at which it
        snaps (0: it holds). Returns the point where it ends."""
        (x1, y1), (x2, y2) = start, end
        dx = (x2 - x1) * bend
        points = [(x1, y1), (x1 + dx, y1), (x2 - dx, y2), (x2, y2)]
        if broken:
            first = [self._between(points[i], points[i + 1], broken) for i in range(3)]
            second = [self._between(first[i], first[i + 1], broken) for i in range(2)]
            points = [points[0], first[0], second[0], self._between(second[0], second[1], broken)]
        d = f"M{_number(points[0][0])} {_number(points[0][1])}C" + " ".join(f"{_number(x)} {_number(y)}" for x, y in points[1:])
        self.path(d, colour, width, at, 0.9)
        if pulse and not broken:
            self._parts.append(f'<path class="p" pathLength="1" style="{self._delay(at + 1.2 + self._random.random())}" d="{d}" '
                               f'fill="none" stroke="var(--ink)" stroke-width="{_number(width + 1.2)}"/>')
        if broken:
            x, y = points[3]
            self.cross(x + 9, y, 15, colour, at + 0.8)
        return points[3]

    @staticmethod
    def _between(a: Point, b: Point, share: float) -> Point:
        return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share

    def arrow(self, start: Point, end: Point, colour: str = "ink", at: float = 0, bend: float = 0.25, width: float = 2) -> None:
        """A bent arrow, the kind drawn next to a note."""
        (x1, y1), (x2, y2) = start, end
        control = ((x1 + x2) / 2 - (y2 - y1) * bend, (y1 + y2) / 2 + (x2 - x1) * bend)
        self.path(f"M{_number(x1)} {_number(y1)}Q{_number(control[0])} {_number(control[1])} {_number(x2)} {_number(y2)}",
                  colour, width, at, 0.5)
        angle = math.atan2(y2 - control[1], x2 - control[0])
        d = ""
        for side in (2.6, -2.5):
            d += f"M{_number(x2 + 12 * math.cos(angle + side))} {_number(y2 + 12 * math.sin(angle + side))}L{_number(x2)} {_number(y2)}"
        self.path(d, colour, width, at + 0.45, 0.2)

    # words

    def text(self, x: float, y: float, text: str, size: float = 16, font: str = "title", colour: str = "ink",
             anchor: str = "start", at: float = 0, turn: float = 0, limit: float = 0, clear: bool = False) -> float:
        """One line of text with its baseline at y; returns its width. ``turn`` rotates it by degrees,
        ``clear`` leaves a rim of blank paper around the letters so that they read well on top of strokes."""
        shown = fit(text, limit, size, font) if limit else text
        rotate = f' transform="rotate({_number(turn)} {_number(x)} {_number(y)})"' if turn else ""
        self._parts.append(f'<g{rotate}><text class="f {font}{" clear" if clear else ""}" style="{self._delay(at)}" x="{_number(x)}" y="{_number(y)}" '
                           f'font-size="{_number(size)}" fill="var(--{colour})" text-anchor="{anchor}" xml:space="preserve">'
                           f"{escape(printable(shown))}</text></g>")
        return text_width(shown, size, font)

    def note(self, x: float, y: float, lines: str | Iterable[str], size: float = 25, colour: str = "ink", at: float = 0,
             turn: float = -3, anchor: str = "start") -> None:
        """Handwriting in the margin, slightly slanted."""
        for number, line in enumerate([lines] if isinstance(lines, str) else lines):
            self.text(x, y + number * size * 0.92, line, size, "hand", colour, anchor, at + number * 0.15, turn, clear=True)

    def heading(self, name: str, verdict: str, marked: str = "", under: str = "", tone: str = "good", limit: float = 1080) -> float:
        """The name of the tool and the verdict in large type. ``marked`` is the part of the verdict to highlight.
        Returns the y coordinate below it."""
        x = 60.0
        self.text(x, 62, "brill", 23)
        x += text_width("brill", 23)
        self.text(x, 62, "Q", 23, colour="gold")
        self.text(x + text_width("Q ", 23), 62, name, 23)
        size = 42.0
        while size > 33 and text_width(verdict, size) > limit:
            size -= 1
        if text_width(verdict, size) > limit:
            size = 38.0
            while size > 27 and len(wrap(verdict, limit, size, lines=9)) > 2:
                size -= 1
        y = 62 + size * 1.42
        for line in wrap(verdict, limit, size):
            if marked and marked in line:
                before = text_width(line[: line.index(marked)], size)
                self.highlight(60 + before - 4, y - size * 0.62, text_width(marked, size) + 8, size * 0.62,
                               "redwash" if tone == "bad" else "mark", 0.5)
            self.text(60, y, line, size, at=0.1)
            y += size * 1.2
        if under:
            self.text(60, y - size * 0.36, under, 17, colour="soft", at=0.3, limit=1080)
            y += 24
        return y - size * 0.4

    # output

    def svg(self, theme: str = "", moving: bool = True) -> str:
        """The picture as SVG. With a theme, "light" or "dark", it stands alone: colours and fonts are inside it.
        Without one it takes both from the page around it."""
        style = _MOTION if moving else ""
        if theme:
            colours = _DARK if theme == "dark" else _LIGHT
            style = f"svg{{{_variables(colours)}}}" + _faces() + _TYPE + style
        sheet = (f'<rect width="{self.width}" height="{self.height}" rx="14" fill="var(--paper)"/>' if theme else "")
        name = f"{escape(printable(self.title))}"
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" role="img" aria-label="{name}" '
                f'stroke-linecap="round" stroke-linejoin="round"><title>{name}</title><desc>{escape(printable(self.description))}</desc>'
                + (f"<style>{style}</style>" if style else "") + sheet + "".join(self._parts) + "</svg>\n")


def printable(text: str) -> str:
    """The text without control characters, broken characters and marks that turn the reading direction."""
    return _UNPRINTABLE.sub("\ufffd", text)


def _variables(colours: dict[str, str]) -> str:
    return ";".join(f"--{name}:{value}" for name, value in colours.items())


def _faces() -> str:
    faces = ""
    for name in _FONTS:
        data = resources.files(__package__).joinpath("assets", f"{name}.woff2").read_bytes()
        faces += (f"@font-face{{font-family:'bq-{name}';src:url(data:font/woff2;base64,{base64.b64encode(data).decode()}) "
                  "format('woff2')}")
    return faces


_TYPE = "".join(f".{name}{{font-family:{family}}}" for name, family in _FONTS.items()) + (
    ".clear{paint-order:stroke;stroke:var(--paper);stroke-width:8px;stroke-linejoin:round}")
_MOTION = ("@keyframes bq-d{from{stroke-dashoffset:1;opacity:0}1%{opacity:1}to{stroke-dashoffset:0;opacity:1}}"
           "@keyframes bq-f{from{opacity:0}to{opacity:1}}"
           "@keyframes bq-p{0%{stroke-dashoffset:.04;opacity:0}5%{opacity:.85}60%{opacity:.85}66%,to{stroke-dashoffset:-1;opacity:0}}"
           ".p{opacity:0;stroke-dasharray:.035 2}"
           "@media (prefers-reduced-motion:no-preference){"
           ".d{stroke-dasharray:1 1;animation:bq-d .6s ease-out both}"
           ".f{animation:bq-f .45s ease-out both}"
           ".p{animation:bq-p 4.5s linear infinite}}"
           "@media print{.d,.f{animation:none;stroke-dashoffset:0}}")
_PAGE = """
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 'Segoe UI',system-ui,-apple-system,sans-serif}
main{max-width:1200px;margin:0 auto;padding:20px 24px 56px}
.stage{overflow-x:auto}.stage svg{display:block;width:100%;min-width:820px;height:auto}
h2{font:600 22px/1.3 'bq-title',Poppins,'Segoe UI',sans-serif;margin:44px 0 12px}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));margin:12px 0 0;border-top:2px solid var(--ink)}
.facts div{padding:14px 18px 12px 0;border-bottom:1px solid var(--faint)}
.facts dt{color:var(--soft);font-size:14px}.facts dd{margin:0;font:600 25px/1.3 'bq-title',Poppins,'Segoe UI',sans-serif}
.wide{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:15px}
th{text-align:left;color:var(--soft);font-weight:600;font-size:14px;border-bottom:2px solid var(--ink);padding:8px 16px 8px 0;white-space:nowrap}
td{border-bottom:1px solid var(--faint);padding:9px 16px 9px 0;vertical-align:top;overflow-wrap:break-word}td:last-child{overflow-wrap:anywhere}
pre,code{font-family:'bq-mono','JetBrains Mono',ui-monospace,Menlo,Consolas,monospace;font-size:13.5px}
pre{background:var(--card);border:1px solid var(--faint);padding:16px 18px;overflow-x:auto;line-height:1.55;margin:0}
.bad{color:var(--red);font-weight:600}.good{color:var(--green);font-weight:600}.warn{color:var(--goldtext);font-weight:600}.soft{color:var(--soft)}
footer{margin-top:52px;color:var(--soft);font-size:14px}a{color:var(--goldtext)}
@media (max-width:600px){main{padding:12px 14px 40px}}
@media print{.stage svg{min-width:0}h2{break-after:avoid}tr{break-inside:avoid}}
"""


def cell(text: object, tone: str = "") -> str:
    """Escaped text for a table, coloured by tone: good, warn, bad, soft or code."""
    safe = escape(printable(str(text)))
    if tone == "code":
        return f"<code>{safe}</code>"
    return f'<span class="{tone}">{safe}</span>' if tone else safe


def section(title: str, body: str) -> str:
    return f"<h2>{escape(printable(title))}</h2>\n{body}\n"


def grid(head: Sequence[str], rows: Sequence[Sequence[str]], limit: int = 1000) -> str:
    """A table. Cells are HTML: make them with ``cell``. Rows past the limit are counted, not shown."""
    lines = "".join("<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>\n" for row in rows[:limit])
    if len(rows) > limit:
        lines += f'<tr><td colspan="{len(head)}" class="soft">and {len(rows) - limit:,} more; the JSON output of the tool has them all</td></tr>\n'
    return (f'<div class="wide"><table><thead><tr>{"".join(f"<th>{escape(printable(h))}</th>" for h in head)}</tr></thead>\n'
            f"<tbody>{lines}</tbody></table></div>")


def listing(text: str) -> str:
    return f"<pre>{escape(printable(text))}</pre>"


def page(stage: Stage, facts: Sequence[tuple[str, object]], sections: Iterable[str], tool: str) -> str:
    """The report: the picture first, then the figures, then the details. One file that works offline."""
    figures = "".join(f"<div><dt>{cell(name)}</dt><dd>{cell(value)}</dd></div>" for name, value in facts)
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none';style-src 'unsafe-inline';font-src data:;img-src data:\">"
            f"<title>{cell(stage.title)}</title>\n<style>:root{{color-scheme:light dark;{_variables(_LIGHT)}}}"
            f"@media (prefers-color-scheme:dark){{:root{{{_variables(_DARK)}}}}}@media print{{:root{{{_variables(_LIGHT)}}}}}"
            f"{_faces()}{_TYPE}{_MOTION}{_PAGE}</style></head>\n<body><main>\n<div class=\"stage\">{stage.svg()}</div>\n"
            f'<dl class="facts">{figures}</dl>\n{"".join(sections)}'
            f'<footer>Made with {escape(tool)} by <a href="{SITE}">brillQ</a>. '
            "This file is self-contained: it loads nothing and sends nothing.</footer>\n</main></body></html>\n")


# How every report begins that this tool has ever written: the page, and the picture alone.
_REPORT = re.compile(
    r'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    r"""<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';font-src data:;img-src data:">"""
    r'<title>|<svg xmlns="http://www\.w3\.org/2000/svg" viewBox="0 0 [0-9.]+ [0-9.]+" role="img" aria-label="[^"]*" '
    r'stroke-linecap="round" stroke-linejoin="round"><title>')


def writable(target: str | Path) -> Path:
    """The place for a report: a name that is free, an empty file, or a report that this tool wrote before. Any other
    file is left as it is, so that a slip of the hand cannot cost a recording, a log or a source file."""
    path = Path(target)
    try:
        kind = path.stat().st_mode
    except OSError:
        return path  # nothing is there; whatever else is wrong shows when the report is written
    if stat.S_ISDIR(kind):
        raise IsADirectoryError(errno.EISDIR, "Is a directory", str(path))
    if not stat.S_ISREG(kind):
        return path  # a device or a pipe has nothing to lose
    with open(path, encoding="utf-8", errors="replace") as file:
        begins = file.read(4096)
    if begins and not _REPORT.match(begins):
        raise ValueError(f"{path} is there and is not a report of this tool, so it is not written over; give the report another name")
    return path


def write(target: str | Path, stage: Stage, html: str) -> Path:
    """Save the result under the given name: the picture alone for .svg (dark when the name ends in "dark"),
    otherwise the HTML report. A file that is there and is not a report stays as it is."""
    path = writable(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    theme = "dark" if path.stem.lower().endswith("dark") else "light"
    path.write_text(stage.svg(theme) if path.suffix.lower() == ".svg" else html, encoding="utf-8", newline="\n")
    return path
