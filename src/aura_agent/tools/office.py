"""office.py — make_office_file: Word, Excel and PowerPoint files made by Aura
itself, with Python's own libraries only (an Office file is a zip of XML), so
it works on a fresh install and offline.

  .docx  text in simple markdown: headings, lists, tables, bold, italic, links
  .xlsx  sheets of rows; "=..." is a live formula. Its result is worked out here
         too (previews don't calculate, and the model sees its totals)
  .pptx  text in simple markdown: every "# heading" starts a slide

Written like write_file writes: inside the project (or an allowed folder), the
old version kept for undo, read back afterwards. An existing file is replaced
only when the call says so: what Aura didn't make itself (pictures, comments,
styles) would be gone.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from ..mediator import BlastRadius, Mediator, ToolSpec, Violation

KINDS = {".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint"}
MAX_CELLS = 200_000
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_ACCENT, _INK, _SOFT = "1F5FA8", "1F2933", "E8EEF6"
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _x(s) -> str:
    return escape(_BAD_XML.sub("", str(s)), {'"': "&quot;"})


def _rels(items: list[tuple[str, str, str]]) -> str:
    """(id, type, target) — a web address is marked as outside the file."""
    return (_HEAD + f'<Relationships xmlns="{_PKG}/relationships">' + "".join(
        f'<Relationship Id="{i}" Type="{_REL}/{t}" Target="{_x(g)}"'
        + (' TargetMode="External"' if t == "hyperlink" else "") + "/>"
        for i, t, g in items) + "</Relationships>")


def _pack(parts: dict[str, str], types: dict[str, str], main: str) -> bytes:
    ct = (_HEAD + f'<Types xmlns="{_PKG}/content-types">'
          f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          + "".join(f'<Override PartName="/{n}" ContentType="application/vnd.openxmlformats-'
                    f'officedocument.{t}+xml"/>' for n, t in types.items()) + "</Types>")
    parts = {"[Content_Types].xml": ct, "_rels/.rels": _rels([("rId1", "officeDocument", main)]),
             **parts}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in parts.items():
            ET.fromstring(xml.encode("utf-8"))           # Never save a part that doesn't parse
            z.writestr(name, xml.encode("utf-8"))
    return buf.getvalue()


# ---------------------------------------------------------- simple markdown --
_INLINE = re.compile(
    r"\[(?P<label>[^\]\n]+)\]\((?P<url>(?:https?://|mailto:)[^\s)]+)\)"
    r"|\*\*(?P<bold>[^*\n]+)\*\*"
    r"|(?<![\w*])\*(?P<ital>[^*\s](?:[^*\n]*[^*\s])?)\*(?![\w*])"
    r"|`(?P<code>[^`\n]+)`"
    r"|(?P<bare>https?://[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'\"])")


def _inline(text: str) -> list[tuple[str, str, str]]:
    """(text, style, url) pieces of one line."""
    out, at = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > at:
            out.append((text[at:m.start()], "", ""))
        if m["label"]:
            out.append((m["label"].replace("**", ""), "link", m["url"]))
        elif m["bare"]:
            out.append((m["bare"], "link", m["bare"]))
        else:
            out.append((m["bold"] or m["ital"] or m["code"],
                        "b" if m["bold"] else "i" if m["ital"] else "code", ""))
        at = m.end()
    if at < len(text):
        out.append((text[at:], "", ""))
    return out


_ITEM = re.compile(r"^(\s*)([-*•]|\d{1,3}[.)])\s+(.*)$")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_NUMBERY = re.compile(r"[-+~≈<>]?\s?[^\w\s]?\s?-?\d[\d.,\s]*\s?(%|[^\w\s]|[A-Z]{3})?")
_TSEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def _row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().removeprefix("|"))
    if cells and not cells[-1].strip():
        cells.pop()
    return [c.strip().replace("\\|", "|") for c in cells]


def blocks(text: str) -> list[tuple]:
    """("h", level, text) · ("li", level, number or 0, text) · ("p", lines) ·
    ("table", rows, each column's side) · ("rule",)."""
    out: list[tuple] = []
    lines = str(text).replace("\r\n", "\n").replace("\t", "    ").split("\n")
    i, para = 0, []

    def flush():
        if para:
            out.append(("p", list(para)))
            para.clear()
    while i < len(lines):
        ln = lines[i]
        head = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", ln)
        item = _ITEM.match(ln)
        if "|" in ln and i + 1 < len(lines) and "-" in lines[i + 1] and "|" in lines[i + 1] \
                and _TSEP.match(lines[i + 1]):
            flush()
            rows = [_row(ln)]
            side = ["r" if c.endswith(":") and not c.startswith(":") else "ctr" if c.endswith(":") else "l"
                    for c in _row(lines[i + 1])]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_row(lines[i]))
                i += 1
            for c in range(len(side)):                   # A column of numbers lines up on the right
                vals = [r[c] for r in rows[1:] if c < len(r) and r[c]]
                if side[c] == "l" and vals and all(_NUMBERY.fullmatch(v.replace("**", "")) for v in vals):
                    side[c] = "r"
            out.append(("table", rows, side + ["l"] * max(len(r) for r in rows)))
            continue
        if not ln.strip():
            flush()
        elif head:
            flush()
            out.append(("h", len(head[1]), head[2]))
        elif _RULE.match(ln):
            flush()
            out.append(("rule",))
        elif item:
            flush()
            num = re.match(r"\d+", item[2])
            out.append(("li", min(2, len(item[1]) // 2), int(num[0]) if num else 0, item[3]))
        else:
            para.append(ln.strip())
        i += 1
    flush()
    return out


# -------------------------------------------------------------------- Word --
_WNS = f'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="{_REL}"'


def _docx(text: str, paper: str) -> tuple[bytes, str]:
    links: list[str] = []
    lists: list[int] = []                                # The start number of each numbered list

    def runs(t: str, bold: bool = False) -> str:
        out = ""
        for s, style, url in _inline(t):
            pr = "<w:b/>" if bold or style == "b" else ""
            pr += "<w:i/>" if style == "i" else ""
            if style == "code":
                pr = '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>' + pr
            if style == "link":
                pr = '<w:rStyle w:val="Hyperlink"/>' + pr
            r = (f"<w:r>{f'<w:rPr>{pr}</w:rPr>' if pr else ''}"
                 f'<w:t xml:space="preserve">{_x(s)}</w:t></w:r>')
            if style == "link":
                links.append(url)
                r = f'<w:hyperlink r:id="rIdL{len(links)}">{r}</w:hyperlink>'
            out += r
        return out

    def para(inner: str, pr: str = "") -> str:
        return f"<w:p>{f'<w:pPr>{pr}</w:pPr>' if pr else ''}{inner}</w:p>"
    width = 9026 if paper == "a4" else 9360
    body, in_list = [], False
    in_was = ""
    for b in blocks(text):
        if b[0] == "h":
            in_list = False
            body.append(para(runs(b[2]), f'<w:pStyle w:val="Heading{min(3, b[1])}"/>'))
        elif b[0] == "li":
            if b[2]:
                if not in_list:
                    lists.append(b[2])
                    in_list = True
                num = len(lists) + 1
            else:
                in_list = in_list and b[1] > 0           # Bullets under a number keep its count
                num = 1
            body.append(para(runs(b[3]), '<w:pStyle w:val="ListParagraph"/><w:numPr><w:ilvl '
                                         f'w:val="{b[1]}"/><w:numId w:val="{num}"/></w:numPr>'))
        elif b[0] == "p":
            in_list = False
            body.append(para("<w:r><w:br/></w:r>".join(runs(x) for x in b[1])))
        elif b[0] == "rule":
            in_list = False
            body.append(para("", '<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" '
                                 'w:color="BFC7D1"/></w:pBdr>'))
        else:
            in_list = False
            cols = max(len(r) for r in b[1])
            longest = [max([4] + [min(40, len(r[c])) for r in b[1] if c < len(r)])
                       for c in range(cols)]
            ws = [width * n // sum(longest) for n in longest]
            t = ('<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/>'
                 f'<w:tblW w:w="{sum(ws)}" w:type="dxa"/><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>'
                 + "".join(f'<w:gridCol w:w="{w}"/>' for w in ws) + "</w:tblGrid>")
            for n, r in enumerate(b[1]):
                t += ('<w:tr><w:trPr><w:cantSplit/>' + ("<w:tblHeader/>" if n == 0 else "")
                      + "</w:trPr>")
                for c, w in enumerate(ws):
                    shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{_SOFT}"/>' if n == 0 else ""
                    cell = r[c] if c < len(r) else ""
                    t += (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shade}</w:tcPr>'
                          + para(runs(cell, bold=n == 0), '<w:spacing w:before="40" w:after="40"/>'
                                 + {"r": '<w:jc w:val="right"/>', "ctr": '<w:jc w:val="center"/>'}.get(b[2][c], ""))
                          + "</w:tc>")
                t += "</w:tr>"
            if body and in_was == "li":
                body.append(para("", '<w:spacing w:after="0" w:line="120" w:lineRule="exact"/>'))
            # Two tables in a row would join into one: a small gap between
            body.append(t + "</w:tbl>" + para("", '<w:spacing w:after="60"/>'))
        in_was = b[0]
    size = 'w:w="11906" w:h="16838"' if paper == "a4" else 'w:w="12240" w:h="15840"'
    doc = (_HEAD + f"<w:document {_WNS}><w:body>{''.join(body)}<w:sectPr><w:pgSz {size}/>"
           '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" '
           'w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>')

    def heading(n: int, sz: int, before: int) -> str:
        return (f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/>'
                '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/>'
                f'<w:spacing w:before="{before}" w:after="100"/><w:outlineLvl w:val="{n - 1}"/></w:pPr>'
                f'<w:rPr><w:b/><w:color w:val="{_ACCENT}"/><w:sz w:val="{sz}"/></w:rPr></w:style>')
    side = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="BFC7D1"/>'
                   for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    styles = (
        _HEAD + f"<w:styles {_WNS}><w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>'
        '<w:sz w:val="22"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
        '<w:spacing w:after="160" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        '<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont"><w:name w:val="Default Paragraph Font"/></w:style>'
        '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr>'
        '<w:tblCellMar><w:left w:w="108" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
        + heading(1, 34, 240) + heading(2, 27, 220) + heading(3, 23, 180)
        + '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
        '<w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="60"/></w:pPr></w:style>'
        '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/>'
        '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>'
        '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:basedOn w:val="TableNormal"/>'
        f"<w:tblPr><w:tblBorders>{side}</w:tblBorders></w:tblPr></w:style></w:styles>")

    def levels(marks: list[tuple[str, str]]) -> str:
        return "".join(
            f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{f}"/><w:lvlText w:val="{t}"/>'
            f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{720 * (n + 1)}" w:hanging="360"/></w:pPr></w:lvl>'
            for n, (f, t) in enumerate(marks))
    numbering = (
        _HEAD + f"<w:numbering {_WNS}>"
        '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
        + levels([("bullet", "•"), ("bullet", "–"), ("bullet", "•")]) + "</w:abstractNum>"
        '<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>'
        + levels([("decimal", "%1."), ("lowerLetter", "%2."), ("lowerRoman", "%3.")]) + "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        + "".join(f'<w:num w:numId="{n}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0">'
                  f'<w:startOverride w:val="{s}"/></w:lvlOverride></w:num>'
                  for n, s in enumerate(lists, 2)) + "</w:numbering>")
    # Without this Word opens the file in its old "compatibility mode"
    settings = (_HEAD + f'<w:settings {_WNS}><w:compat><w:compatSetting w:name="compatibilityMode" '
                'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>')
    data = _pack(
        {"word/document.xml": doc, "word/settings.xml": settings, "word/styles.xml": styles, "word/numbering.xml": numbering,
         "word/_rels/document.xml.rels": _rels(
             [("rId1", "styles", "styles.xml"), ("rId2", "numbering", "numbering.xml"),
              ("rId3", "settings", "settings.xml")]
             + [(f"rIdL{n}", "hyperlink", u) for n, u in enumerate(links, 1)])},
        {"word/document.xml": "wordprocessingml.document.main",
         "word/styles.xml": "wordprocessingml.styles",
         "word/settings.xml": "wordprocessingml.settings",
         "word/numbering.xml": "wordprocessingml.numbering"}, "word/document.xml")
    words = len(re.findall(r"\w+", text))
    return data, f"{words:,} words"


# ------------------------------------------------------------------- Excel --
_SNS = f'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{_REL}"'
_NUM = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d{1,10})?")
_NEWER = ("IFS", "SWITCH", "MAXIFS", "MINIFS", "TEXTJOIN", "CONCAT", "XLOOKUP", "XMATCH")
_SPILL = ("FILTER", "SORT", "SORTBY", "UNIQUE", "SEQUENCE", "LET", "LAMBDA")
FORMATS = {"money": "#,##0.00", "whole": "#,##0", "percent": "0.0%", "date": "yyyy-mm-dd",
           "text": "@"}


def col_name(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def col_number(s: str) -> int:
    n = 0
    for ch in s.upper():
        n = n * 26 + ord(ch) - 64
    return n


def _value(v):
    """What a cell holds: a number and a date are real ones, so they add up."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    s = str(v)
    t = s.strip()
    if _NUM.fullmatch(t):
        return float(t) if "." in t else int(t)
    if re.fullmatch(r"\d{4}-\d\d-\d\d", t):
        try:
            d = date.fromisoformat(t)
            return d if d.year >= 1901 else s
        except ValueError:
            pass
    return s


class _Formula(str):
    pass


def _check_formula(f: str, where: str) -> str:
    """A formula Excel can't read makes it refuse the whole file: say so now."""
    bare = re.sub(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'', "0", f)
    why = ""
    if '"' in bare:
        why = "a quote isn't closed"
    elif bare.count("(") != bare.count(")"):
        why = "the brackets don't match"
    elif ";" in bare:
        why = "separate the parts with commas, not semicolons"
    elif not f.strip() or re.search(r"[-+*/^&=<>,(]\s*$", bare) or re.search(r"[*/^]\s*[*/^)]", bare):
        why = "it isn't complete"
    spill = [n for n in _SPILL if re.search(rf"\b{n}\s*\(", bare, re.I)]
    if spill:
        why = f"{spill[0]} isn't supported here — use SUMIFS, COUNTIFS, INDEX/MATCH or plain rows"
    if why:
        raise ValueError(f"the formula in {where} (={f}) wouldn't open in Excel: {why}. "
                         "Nothing was written")
    return re.sub(rf"(?<![\w.])({'|'.join(_NEWER)})(\s*\()", r"_xlfn.\1\2", f, flags=re.I)


class _Unknown(Exception):
    """A formula this small calculator doesn't cover: Excel works it out."""


class _CellError(Exception):
    pass


_TOK = re.compile(
    r"\s*(?:(?P<num>\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)|(?P<str>\"(?:[^\"]|\"\")*\")"
    r"|(?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_]\w*)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?(?![\w(]))"
    r"|(?P<name>[A-Za-z_][\w.]*)|(?P<op><>|<=|>=|[-+*/^&=<>(),%]))")


class _Calc:
    """The results of everyday formulas. Anything else raises _Unknown."""

    def __init__(self, sheets: dict[str, dict]):
        self.sheets = {k.lower(): v for k, v in sheets.items()}
        self.done: dict = {}

    def cell(self, sheet: str, r: int, c: int):
        v = self.sheets[sheet].get((r, c))
        if not isinstance(v, _Formula):
            return (v - date(1899, 12, 30)).days if isinstance(v, date) else v
        key = (sheet, r, c)
        if key not in self.done:
            self.done[key] = _CellError("it refers to itself")
            try:
                self.done[key] = self.work(sheet, v)
            except (_Unknown, _CellError) as e:
                self.done[key] = e
            except RecursionError:
                self.done[key] = _Unknown()
        if isinstance(self.done[key], Exception):
            raise self.done[key]
        return self.done[key]

    def work(self, sheet: str, text: str):
        toks, at = [], 0
        text = text.rstrip()
        while at < len(text):
            m = _TOK.match(text, at)
            if not m:
                raise _Unknown()
            toks.append((m.lastgroup, m[m.lastgroup]))
            at = m.end()
        toks.append(("end", ""))
        pos = [0]

        def peek():
            return toks[pos[0]][1] if toks[pos[0]][0] == "op" else None

        def take():
            pos[0] += 1
            return toks[pos[0] - 1]

        def one(v):
            if isinstance(v, list):
                if len(v) != 1:
                    raise _Unknown()
                v = v[0]
            return v

        def num(v):
            v = one(v)
            if v is None or v == "":
                if v == "":
                    raise _CellError("text where a number is needed (#VALUE!)")
                return 0
            if isinstance(v, str):
                raise _CellError("text where a number is needed (#VALUE!)")
            return v

        def compare():
            a = join()
            while peek() in ("=", "<>", "<", ">", "<=", ">="):
                op = take()[1]
                x, y = one(a), one(join())
                x, y = (x.lower() if isinstance(x, str) else x), (y.lower() if isinstance(y, str) else y)
                x = ("" if isinstance(y, str) else 0) if x is None else x
                y = ("" if isinstance(x, str) else 0) if y is None else y
                if isinstance(x, str) != isinstance(y, str):
                    if op not in ("=", "<>"):
                        raise _Unknown()
                    a = op == "<>"
                else:
                    a = {"=": x == y, "<>": x != y, "<": x < y, ">": x > y,
                         "<=": x <= y, ">=": x >= y}[op]
            return a

        def join():
            a = add()
            while peek() == "&":
                take()
                a, b = one(a), one(add())
                if any(isinstance(v, (bool, float)) for v in (a, b)):
                    raise _Unknown()                     # Excel's own number wording
                a = ("" if a is None else str(a)) + ("" if b is None else str(b))
            return a

        def add():
            a = mul()
            while peek() in ("+", "-"):
                op = take()[1]
                b = num(mul())
                a = num(a) + b if op == "+" else num(a) - b
            return a

        def mul():
            a = power()
            while peek() in ("*", "/"):
                op = take()[1]
                b = num(power())
                if op == "/" and b == 0:
                    raise _CellError("it divides by zero (#DIV/0!)")
                a = num(a) * b if op == "*" else num(a) / b
            return a

        def power():
            a = unary()
            while peek() == "^":
                take()
                b = num(unary())
                try:
                    a = num(a) ** b
                except (OverflowError, ZeroDivisionError):
                    raise _CellError("the number is out of range (#NUM!)") from None
                if isinstance(a, complex):
                    raise _CellError("the number is out of range (#NUM!)")
            return a

        def unary():
            if peek() in ("-", "+"):
                return -num(unary()) if take()[1] == "-" else unary()
            a = atom()
            while peek() == "%":
                take()
                a = num(a) / 100
            return a

        def atom():
            kind, s = take()
            if kind == "num":
                return float(s) if re.search(r"[.eE]", s) else int(s)
            if kind == "str":
                return s[1:-1].replace('""', '"')
            if kind == "ref":
                return self.area(sheet, s)
            if kind == "op" and s == "(":
                a = compare()
                if take()[1] != ")":
                    raise _Unknown()
                return a
            if kind == "name" and s.upper() in ("TRUE", "FALSE"):
                return s.upper() == "TRUE"
            if kind == "name" and peek() == "(":
                take()
                args = []
                if peek() == ")":
                    take()
                else:
                    while True:
                        try:
                            args.append(compare())
                        except _CellError as e:
                            raise _Unknown() if s.upper().startswith("IF") else e
                        end = take()[1]
                        if end == ")":
                            break
                        if end != ",":
                            raise _Unknown()
                return func(s.upper(), args)
            raise _Unknown()

        def func(name, args):
            flat = [v for a in args for v in (a if isinstance(a, list) else [a])]
            nums = [v for a in args for v in (a if isinstance(a, list) else [num(a)])
                    if isinstance(v, (int, float)) and not isinstance(v, bool)] \
                if name in ("SUM", "AVERAGE", "MIN", "MAX", "COUNT") else []
            if name == "SUM":
                return sum(nums)
            if name in ("AVERAGE", "MIN", "MAX"):
                if not nums:
                    if name == "AVERAGE":
                        raise _CellError("there is nothing to average (#DIV/0!)")
                    return 0
                return sum(nums) / len(nums) if name == "AVERAGE" else (min if name == "MIN" else max)(nums)
            if name == "COUNT":
                return len(nums)
            if name == "COUNTA":
                return sum(v is not None for v in flat)
            if name in ("SUMIF", "AVERAGEIF", "COUNTIF") and len(args) >= 2 and isinstance(args[0], list):
                pairs = [(args[0], args[1])]
                out = args[2] if len(args) > 2 else args[0]
            elif name in ("SUMIFS", "AVERAGEIFS") and len(args) >= 3 and len(args) % 2:
                out, pairs = args[0], list(zip(args[1::2], args[2::2]))
            elif name == "COUNTIFS" and args and len(args) % 2 == 0:
                out, pairs = args[0], list(zip(args[::2], args[1::2]))
            elif name == "IF" and len(args) in (2, 3):
                return one(args[1]) if num(args[0]) else (one(args[2]) if len(args) > 2 else False)
            elif name == "ROUND" and len(args) == 2:
                from decimal import ROUND_HALF_UP, Decimal
                v = Decimal(repr(num(args[0]))).quantize(Decimal(1).scaleb(-int(num(args[1]))),
                                                         ROUND_HALF_UP)
                return float(v)
            elif name == "ABS" and len(args) == 1:
                return abs(num(args[0]))
            else:
                raise _Unknown()
            if not all(isinstance(r, list) and len(r) == len(out) for r, _ in pairs):
                raise _Unknown()
            tests = [(r, matcher(one(w))) for r, w in pairs]
            hit = [n for n in range(len(out)) if all(t(r[n]) for r, t in tests)]
            if name.startswith("COUNT"):
                return len(hit)
            got = [out[n] for n in hit if isinstance(out[n], (int, float))
                   and not isinstance(out[n], bool)]
            if name.startswith("AVERAGE"):
                if not got:
                    raise _CellError("there is nothing to average (#DIV/0!)")
                return sum(got) / len(got)
            return sum(got)

        def matcher(want):
            op, w = "=", want
            if isinstance(want, str):
                m = re.match(r"(<>|<=|>=|<|>|=)?(.*)$", want, re.S)
                op, w = m[1] or "=", _value(m[2])
                if isinstance(w, date):
                    w = (w - date(1899, 12, 30)).days
                if isinstance(w, str) and re.search(r"[*?~]", w):
                    raise _Unknown()
            if w is None or w == "":
                raise _Unknown()

            def test(v):
                if isinstance(w, str) != isinstance(v, str) or v is None:
                    return op == "<>"
                a, b = (v.lower(), w.lower()) if isinstance(w, str) else (v, w)
                return {"=": a == b, "<>": a != b, "<": a < b, ">": a > b,
                        "<=": a <= b, ">=": a >= b}[op]
            return test
        out = one(compare())
        if toks[pos[0]][0] != "end":
            raise _Unknown()
        return 0 if out is None else out

    def area(self, sheet: str, ref: str):
        if "!" in ref:
            name, ref = ref.rsplit("!", 1)
            sheet = name.strip("'").replace("''", "'").lower()
            if sheet not in self.sheets:
                raise _CellError(f"there is no sheet called {name} (#REF!)")
        ends = [re.fullmatch(r"([A-Za-z]+)(\d+)", p).groups()
                for p in ref.replace("$", "").split(":")]
        (c1, r1), (c2, r2) = ends[0], ends[-1]
        c1, c2 = sorted((col_number(c1), col_number(c2)))
        r1, r2 = sorted((int(r1), int(r2)))
        if (c2 - c1 + 1) * (r2 - r1 + 1) > MAX_CELLS:
            raise _Unknown()
        got = [self.cell(sheet, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
        return got if ":" in ref else got[0]


def _sheets_of(sheets, read_csv) -> list[dict]:
    if isinstance(sheets, dict):
        sheets = [sheets]
    if not isinstance(sheets, list) or not sheets or not all(isinstance(s, dict) for s in sheets):
        raise ValueError('an Excel file needs sheets=[{"name": "...", "rows": [["Item", "Cost"], '
                         '["Rent", 820], ["Total", "=SUM(B2:B2)"]]}]')
    out, names, total = [], set(), 0
    for n, s in enumerate(sheets, 1):
        name = re.sub(r"[\[\]:*?/\\]", " ", str(s.get("name") or f"Sheet{n}")).strip().strip("'")[:31]
        if not name or name.lower() in names:
            raise ValueError(f"sheet {n} needs its own name (two sheets can't share one)")
        names.add(name.lower())
        cells: dict = {}
        rows = [[_value(v) for v in r] for r in read_csv(str(s["from_csv"]))] if s.get("from_csv") else []
        more = s.get("rows") or []
        if not isinstance(more, list) or not all(isinstance(r, list) for r in more):
            raise ValueError(f"sheet '{name}': rows is a list of rows, each a list of cells")
        start = len(rows)
        for r in more:
            if any(isinstance(v, (list, dict)) for v in r):
                raise ValueError(f"sheet '{name}': a cell is text, a number, a formula or empty")
            rows.append([v if isinstance(v, str) and v.startswith("=") else _value(v) for v in r])
        for r, row in enumerate(rows, 1):
            for c, v in enumerate(row, 1):
                if v is None or v == "":
                    continue
                # Only the model's own rows hold formulas: in a CSV "=..." is just text
                if r > start and isinstance(v, str) and v.startswith("=") and len(v) > 1:
                    v = _Formula(_check_formula(v[1:], f"{name}!{col_name(c)}{r}"))
                cells[(r, c)] = v
        for at, v in (s.get("cells") or {}).items():
            m = re.fullmatch(r"([A-Za-z]{1,3})([1-9]\d{0,6})", str(at).strip())
            if not m:
                raise ValueError(f"sheet '{name}': '{at}' isn't a cell like E2")
            v = (_Formula(_check_formula(v[1:], f"{name}!{at}"))
                 if isinstance(v, str) and v.startswith("=") and len(v) > 1 else _value(v))
            cells[(int(m[2]), col_number(m[1]))] = v
        total += len(cells)
        if total > MAX_CELLS:
            raise ValueError(f"that is more than {MAX_CELLS:,} cells — too much for this tool")
        if cells and (max(c for _, c in cells) > 16384 or max(r for r, _ in cells) > 1048576):
            raise ValueError(f"sheet '{name}' is bigger than Excel allows")
        fmts = {}
        for c, f in (s.get("formats") or {}).items():
            if not re.fullmatch(r"[A-Za-z]{1,3}", str(c)):
                raise ValueError(f"sheet '{name}': formats is by column letter, like {{\"D\": \"money\"}}")
            f = FORMATS.get(str(f).lower(), str(f))
            if f.count('"') % 2 or len(f) > 80:
                raise ValueError(f"sheet '{name}': '{f}' isn't a number format")
            fmts[col_number(c)] = f
        bold = {int(b) for b in (s.get("bold_rows") or []) if str(b).isdigit()}
        first = [cells.get((1, c)) for c in range(1, max([1] + [c for _, c in cells]) + 1)]
        head = sum(v is not None for v in first) > 1 and all(
            v is None or (isinstance(v, str) and not isinstance(v, _Formula)) for v in first)
        out.append({"name": name, "cells": cells, "formats": fmts, "bold": bold, "head": head})
    return out


def _xlsx(sheets: list[dict]) -> tuple[bytes, str]:
    calc = _Calc({s["name"]: s["cells"] for s in sheets})
    fmt_ids: dict[str, int] = {}
    xfs: list[tuple] = [(0, 0, 0, "")]                  # Format, font, fill, alignment

    def style(fmt: str = "", bold: bool = False, head: bool = False, side: str = "") -> int:
        if fmt and fmt not in fmt_ids:
            fmt_ids[fmt] = 164 + len(fmt_ids)
        key = (fmt_ids.get(fmt, 0), 1 if bold or head else 0, 2 if head else 0, side)
        if key not in xfs:
            xfs.append(key)
        return xfs.index(key)
    parts, types, results, wrong, unsure = {}, {}, [], [], 0
    for n, s in enumerate(sheets, 1):
        cells, key = s["cells"], s["name"].lower()
        auto = {}
        for c in {c for _, c in cells}:
            fl = []
            for (r, k), v in cells.items():
                if k == c and isinstance(v, _Formula):
                    try:
                        v = calc.cell(key, r, c)
                    except (_Unknown, _CellError):
                        continue
                if k == c and isinstance(v, float):
                    fl.append(v)
            if fl and all(abs(v * 100 - round(v * 100)) < 1e-6 for v in fl):
                auto[c] = FORMATS["money"]              # 64.5 and 820 line up as 64.50 and 820.00
        width: dict[int, int] = {}
        rows: dict[int, list[str]] = {}
        for (r, c), v in sorted(cells.items()):
            at = f"{col_name(c)}{r}"
            head, bold = s["head"] and r == 1, r in s["bold"]
            fmt = s["formats"].get(c, "")
            shown = v
            if isinstance(v, _Formula):
                tag, val = "", ""
                try:
                    shown = calc.cell(key, r, c)
                    if isinstance(shown, bool):
                        tag, val = ' t="b"', f"<v>{int(shown)}</v>"
                    elif isinstance(shown, str):
                        tag, val = ' t="str"', f"<v>{_x(shown)}</v>"
                    else:
                        shown = round(shown, 10) if isinstance(shown, float) else shown
                        val = f"<v>{shown!r}</v>"
                    results.append((s["name"], at, shown))
                except _CellError as e:
                    shown = ""
                    wrong.append(f"{s['name']}!{at}: {e}")
                except _Unknown:
                    shown = "0000000000"
                    unsure += 1
                num = isinstance(shown, (int, float)) and not isinstance(shown, bool)
                st = style(fmt or (auto.get(c, "") if num else ""), bold, head)
                rows.setdefault(r, []).append(f'<c r="{at}" s="{st}"{tag}><f>{_x(v)}</f>{val}</c>')
            elif isinstance(v, bool):
                rows.setdefault(r, []).append(f'<c r="{at}" s="{style("", bold, head)}" t="b"><v>{int(v)}</v></c>')
            elif isinstance(v, (int, float)):
                if v != v or v in (float("inf"), float("-inf")):
                    raise ValueError(f"{s['name']}!{at} isn't a number Excel knows")
                st = style(fmt or auto.get(c, ""), bold, head)
                rows.setdefault(r, []).append(f'<c r="{at}" s="{st}"><v>{v!r}</v></c>')
            elif isinstance(v, date):
                st = style(fmt or FORMATS["date"], bold, head, "left")
                rows.setdefault(r, []).append(
                    f'<c r="{at}" s="{st}"><v>{(v - date(1899, 12, 30)).days}</v></c>')
                shown = "0000-00-00"
            else:
                if len(v) > 32767:
                    raise ValueError(f"{s['name']}!{at} has more text than an Excel cell holds")
                below = cells.get((2, c))                # A heading sits over its numbers
                st = style("", bold, head, "wrap" if len(v) > 60 or "\n" in v else "right" if head
                           and isinstance(below, (int, float, _Formula)) and not isinstance(below, bool) else "")
                rows.setdefault(r, []).append(
                    f'<c r="{at}" s="{st}" t="inlineStr"><is><t xml:space="preserve">{_x(v)}</t></is></c>')
            size = max(len(x) for x in (f"{shown:,.2f}" if isinstance(shown, float) else str(shown)).split("\n"))
            # A long line above or below a table shouldn't stretch its first column
            alone = sum(k[0] == r for k in ((r, c - 1), (r, c + 1)) if k in cells) == 0
            if not (alone and size > 30):
                width[c] = max(width.get(c, 0), size + (2 if head or bold else 0))
        cols = "".join(f'<col min="{c}" max="{c}" width="{min(60, max(10, w + 3))}" customWidth="1"/>'
                       for c, w in sorted(width.items()))
        pane = ('<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                '<selection pane="bottomLeft"/>' if s["head"] and len(rows) > 1 else "")
        name = f"xl/worksheets/sheet{n}.xml"
        parts[name] = (
            _HEAD + f'<worksheet {_SNS}><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews>'
            f'<sheetView workbookViewId="0"{" tabSelected=" + chr(34) + "1" + chr(34) if n == 1 else ""}>{pane}</sheetView></sheetViews>'
            + (f"<cols>{cols}</cols>" if cols else "") + "<sheetData>"
            + "".join(f'<row r="{r}">{"".join(cs)}</row>' for r, cs in sorted(rows.items()))
            + '</sheetData><pageSetup orientation="portrait" fitToWidth="1" fitToHeight="0"/></worksheet>')
        types[name] = "spreadsheetml.worksheet"
    count = len(sheets)
    parts["xl/workbook.xml"] = (
        _HEAD + f"<workbook {_SNS}><sheets>"
        + "".join(f'<sheet name="{_x(s["name"])}" sheetId="{n}" r:id="rId{n}"/>'
                  for n, s in enumerate(sheets, 1)) + '</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
    parts["xl/_rels/workbook.xml.rels"] = _rels(
        [(f"rId{n}", "worksheet", f"worksheets/sheet{n}.xml") for n in range(1, count + 1)]
        + [(f"rId{count + 1}", "styles", "styles.xml")])
    font = '<sz val="11"/><color rgb="FF{}"/><name val="Calibri"/><family val="2"/>'.format(_INK)
    parts["xl/styles.xml"] = (
        _HEAD + f"<styleSheet {_SNS}>"
        + (f'<numFmts count="{len(fmt_ids)}">' + "".join(
            f'<numFmt numFmtId="{i}" formatCode="{_x(f)}"/>' for f, i in fmt_ids.items())
           + "</numFmts>" if fmt_ids else "")
        + f'<fonts count="2"><font>{font}</font><font><b/>{font}</font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        f'<fill><patternFill patternType="solid"><fgColor rgb="FF{_SOFT}"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        f'<cellXfs count="{len(xfs)}">' + "".join(
            f'<xf numFmtId="{a}" fontId="{b}" fillId="{c}" borderId="0" xfId="0" applyNumberFormat="1" '
            'applyFont="1" applyFill="1"' + (' applyAlignment="1"><alignment '
                                  + ('vertical="top" wrapText="1"' if d == "wrap" else f'horizontal="{d}"')
                                  + "/></xf>" if d else "/>")
            for a, b, c, d in xfs)
        + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    types.update({"xl/workbook.xml": "spreadsheetml.sheet.main", "xl/styles.xml": "spreadsheetml.styles"})
    said = f"{count} sheet{'s' * (count != 1)}, {sum(len(s['cells']) for s in sheets):,} cells"
    if results:
        said += "; formulas work out to: " + ", ".join(
            f"{(sh + '!') if count > 1 else ''}{at} = {v}" for sh, at, v in results[:25])
        if len(results) > 25:
            said += f" and {len(results) - 25} more"
    if unsure:
        said += f"; {unsure} formula{'s' * (unsure != 1)} left for Excel to work out when it opens"
    if wrong:
        said += ("; THESE FORMULAS SHOW AN ERROR — fix them and make the file again: "
                 + "; ".join(wrong[:10]))
    return _pack(parts, types, "xl/workbook.xml"), said


# -------------------------------------------------------------- PowerPoint --
_PNS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        f'xmlns:r="{_REL}" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
_EMU = 12700                                             # One point
_TREE = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm>'
         '<a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')
# Left, top, width, height in points; a slide is 960 x 540
_TITLE, _BODY = (56, 34, 848, 66), (56, 118, 848, 368)
_BIG, _SUB = (72, 160, 816, 120), (72, 292, 816, 110)


def _box(b) -> str:
    x, y, w, h = (int(v * _EMU) for v in b)
    return f'<a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/>'


def _shape(n: int, name: str, ph: str, paras: str, box=None, body: str = "<a:bodyPr/>") -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="{name}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr><p:ph {ph}/></p:nvPr></p:nvSpPr><p:spPr>'
            + (f"<a:xfrm>{_box(box)}</a:xfrm>" if box else "") +
            f"</p:spPr><p:txBody>{body}<a:lstStyle/>{paras}</p:txBody></p:sp>")


def _lines_at(paras: list[tuple], size: float) -> float:
    """How high the text is (points) at a size: Calibri is about half as wide as high."""
    high = 0.0
    for p in paras:
        level = p[0]
        room = max(10, (_BODY[2] - 20 - 26 * (level + 1)) / (size * 0.5))
        for ln in p[2]:
            n = len("".join(s for s, _, _ in _inline(ln)))
            high += max(1, -(-n // room)) * size * 1.2
        high += size * 0.4
    return high


def _slides(text: str) -> list[dict]:
    out: list[dict] = []
    top = min([b[1] for b in blocks(text) if b[0] == "h"] or [1])
    for b in blocks(text):
        if b[0] == "h" and b[1] == top:
            out.append({"title": b[2], "text": [], "tables": []})
            continue
        if b[0] == "rule":
            continue                                     # The headings already part the slides
        if not out:
            raise ValueError("start every slide with a line like '# Slide title' — "
                             "there is text before the first one")
        s = out[-1]
        if b[0] == "h":
            s["text"].append((0, "head", [b[2]]))
        elif b[0] == "li":
            s["text"].append((b[1], b[2] or "dot", [b[3]]))
        elif b[0] == "p":
            s["text"].append((0, "", b[1]))
        else:
            s["tables"].append(b[1:])
    if not out:
        raise ValueError("a PowerPoint file needs text: every slide starts with '# Slide title'")
    return out


def _pptx(text: str) -> tuple[bytes, str]:
    slides, full = _slides(text), []
    parts, types = {}, {}
    for n, s in enumerate(slides, 1):
        links: list[str] = []

        def runs(t: str, size: float = 0, bold: bool = False, color: str = "") -> str:
            out = ""
            for x, style, url in _inline(t):
                attr = (f' sz="{int(size * 100)}"' if size else "") + (' b="1"' if bold or style == "b" else "") \
                    + (' i="1"' if style == "i" else "")
                inner = f'<a:solidFill><a:schemeClr val="{color}"/></a:solidFill>' if color else ""
                if style == "code":
                    inner += '<a:latin typeface="Consolas"/>'
                if style == "link":
                    links.append(url)
                    inner += f'<a:hlinkClick r:id="rIdL{len(links)}"/>'
                out += f'<a:r><a:rPr{attr} dirty="0">{inner}</a:rPr><a:t>{_x(x)}</a:t></a:r>'
            return out

        def paras(items: list[tuple], size: float = 0, plain: bool = False) -> str:
            out = ""
            for level, mark, lines in items:
                attr = f' lvl="{level}"' if level else ""
                bullet = ""
                if plain or mark in ("", "head"):
                    attr += ' marL="0" indent="0"'
                    bullet = "<a:buNone/>"
                elif mark != "dot":
                    attr += f' marL="{(26 * level + 34) * _EMU}" indent="{-34 * _EMU}"'
                    bullet = f'<a:buFont typeface="+mj-lt"/><a:buAutoNum type="arabicPeriod" startAt="{mark}"/>'
                out += (f"<a:p><a:pPr{attr}>{bullet}</a:pPr>"
                        + "<a:br/>".join(runs(ln, size, mark == "head") for ln in lines) + "</a:p>")
            return out or "<a:p/>"
        cover = n == 1 and not s["tables"] and len(s["text"]) <= 3 \
            and all(t[1] == "" and len(" ".join(t[2])) < 200 for t in s["text"])
        title = f"<a:p>{runs(s['title'])}</a:p>"
        if cover:
            layout = 1
            shapes = _shape(2, "Title 1", 'type="ctrTitle"', title) \
                + (_shape(3, "Subtitle 2", 'type="subTitle" idx="1"', paras(s["text"], plain=True))
                   if s["text"] else "")
        else:
            layout = 2 if s["text"] else 3
            shapes = _shape(2, "Title 1", 'type="title"', title)
            rows = sum(len(t) for t, _ in s["tables"])
            room = _BODY[3]
            if s["text"]:
                if s["tables"]:
                    room = min(_BODY[3] * 0.5, _lines_at(s["text"], 24) + 14)
                size = next((z for z in (28, 26, 24, 22, 20, 18, 16, 14) if _lines_at(s["text"], z) <= room), 12)
                if size < 16:                            # Too small to read from the back of a room
                    full.append(n)
                shapes += _shape(3, "Content 2", 'idx="1"', paras(s["text"], size),
                                 (*_BODY[:3], room) if s["tables"] else None)
            else:
                room = -14
            y = _BODY[1] + room + 14
            left = _BODY[1] + _BODY[3] - y
            each = min(42.0, left / max(1, rows + len(s["tables"]) - 1))
            if s["tables"] and each < 22:
                full.append(n)
            each = max(17.0, each)
            for k, (t, side) in enumerate(s["tables"]):
                cols = max(len(r) for r in t)
                longest = [max([5] + [min(40, len(r[c])) for r in t if c < len(r)]) for c in range(cols)]
                ws = [int(_BODY[2] * _EMU * v / sum(longest)) for v in longest]
                z = max(10, min(20, int(each * 0.5)))
                edges = "".join(f'<a:{e} w="0"><a:noFill/></a:{e}>' for e in ("lnL", "lnR", "lnT")) \
                    + '<a:lnB w="6350"><a:solidFill><a:srgbClr val="C9D3DF"/></a:solidFill></a:lnB>'
                g = "".join(f'<a:gridCol w="{w}"/>' for w in ws)
                for i, r in enumerate(t):
                    g += f'<a:tr h="{int(each * _EMU)}">'
                    for c in range(cols):
                        fill = "accent1" if i == 0 else "bg1" if i % 2 else "bg2"
                        g += (f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:pPr algn="{side[c]}"/>'
                              + runs(r[c] if c < len(r) else "", z, i == 0, "bg1" if i == 0 else "tx1")
                              + f'</a:p></a:txBody><a:tcPr anchor="ctr" marT="25400" marB="25400">{edges}<a:solidFill><a:schemeClr val="{fill}"/>'
                              "</a:solidFill></a:tcPr></a:tc>")
                    g += "</a:tr>"
                shapes += (
                    f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{10 + k}" name="Table {k + 1}"/>'
                    '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/>'
                    '</p:nvGraphicFramePr><p:xfrm>' + _box((_BODY[0], y, _BODY[2], each * len(t))) +
                    '</p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
                    f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{g.split("<a:tr", 1)[0]}</a:tblGrid>'
                    f'<a:tr{g.split("<a:tr", 1)[1]}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
                y += each * (len(t) + 1)
        parts[f"ppt/slides/slide{n}.xml"] = (
            _HEAD + f"<p:sld {_PNS}><p:cSld><p:spTree>{_TREE}{shapes}</p:spTree></p:cSld>"
            "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>")
        parts[f"ppt/slides/_rels/slide{n}.xml.rels"] = _rels(
            [("rId1", "slideLayout", f"../slideLayouts/slideLayout{layout}.xml")]
            + [(f"rIdL{i}", "hyperlink", u) for i, u in enumerate(links, 1)])
        types[f"ppt/slides/slide{n}.xml"] = "presentationml.slide"

    def hint(t: str) -> str:
        return f"<a:p><a:r><a:rPr/><a:t>{t}</a:t></a:r></a:p>"

    def big(size: int, color: str, bold: bool, anchor: str) -> str:
        return (f'<a:bodyPr lIns="0" anchor="{anchor}"><a:normAutofit/></a:bodyPr><a:lstStyle><a:lvl1pPr marL="0" indent="0" algn="l">'
                f'<a:buNone/><a:defRPr sz="{size}" b="{int(bold)}"><a:solidFill><a:schemeClr val="{color}"/></a:solidFill>'
                "</a:defRPr></a:lvl1pPr></a:lstStyle>")

    def ph(n: int, name: str, kind: str, box, look: str, t: str) -> str:
        return _shape(n, name, kind, hint(t), box).replace("<a:bodyPr/><a:lstStyle/>", look)
    bar = ('<p:sp><p:nvSpPr><p:cNvPr id="9" name="Line"/><p:cNvSpPr/><p:nvPr userDrawn="1"/></p:nvSpPr><p:spPr><a:xfrm>'
           + _box((56, 102, 64, 3)) + '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill>'
           '<a:schemeClr val="accent1"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>')
    layouts = [
        ("title", "Title Slide",
         ph(2, "Title 1", 'type="ctrTitle"', _BIG, big(4400, "bg1", True, "b"), "Title")
         + ph(3, "Subtitle 2", 'type="subTitle" idx="1"', _SUB, big(2200, "bg2", False, "t"), "Subtitle"),
         '<p:bg><p:bgPr><a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'),
        ("obj", "Title and Content",
         _shape(2, "Title 1", 'type="title"', hint("Title")) + _shape(3, "Content 2", 'idx="1"', hint("Text")) + bar, ""),
        ("titleOnly", "Title Only", _shape(2, "Title 1", 'type="title"', hint("Title")) + bar, "")]
    for n, (kind, name, shapes, bg) in enumerate(layouts, 1):
        parts[f"ppt/slideLayouts/slideLayout{n}.xml"] = (
            _HEAD + f'<p:sldLayout {_PNS} type="{kind}" preserve="1"><p:cSld name="{name}">{bg}<p:spTree>{_TREE}{shapes}'
            "</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>")
        parts[f"ppt/slideLayouts/_rels/slideLayout{n}.xml.rels"] = _rels(
            [("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")])
        types[f"ppt/slideLayouts/slideLayout{n}.xml"] = "presentationml.slideLayout"
    font = '<a:solidFill><a:schemeClr val="{}"/></a:solidFill><a:latin typeface="+m{}-lt"/><a:ea typeface="+m{}-ea"/><a:cs typeface="+m{}-cs"/>'
    lvls = "".join(
        f'<a:lvl{i + 1}pPr marL="{26 * (i + 1) * _EMU}" indent="{-20 * _EMU}" algn="l" defTabSz="914400"><a:spcBef><a:spcPts val="700"/></a:spcBef>'
        f'<a:buClr><a:schemeClr val="accent1"/></a:buClr><a:buFont typeface="Arial"/><a:buChar char="•"/><a:defRPr sz="{z}" kern="1200">'
        + font.format("tx1", "n", "n", "n") + f"</a:defRPr></a:lvl{i + 1}pPr>" for i, z in enumerate((2400, 2000, 1800)))
    parts["ppt/slideMasters/slideMaster1.xml"] = (
        _HEAD + f"<p:sldMaster {_PNS}><p:cSld><p:bg><p:bgRef idx=\"1001\"><a:schemeClr val=\"bg1\"/></p:bgRef></p:bg><p:spTree>{_TREE}"
        + _shape(2, "Title 1", 'type="title"', hint("Title"), _TITLE, '<a:bodyPr lIns="0" anchor="b"><a:normAutofit/></a:bodyPr>')
        + _shape(3, "Text 2", 'type="body" idx="1"', hint("Text"), _BODY, '<a:bodyPr lIns="0">' "<a:normAutofit/></a:bodyPr>")
        + '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst>'
        + "".join(f'<p:sldLayoutId id="{2147483648 + n}" r:id="rId{n}"/>' for n in (1, 2, 3))
        + '</p:sldLayoutIdLst><p:txStyles><p:titleStyle><a:lvl1pPr algn="l" defTabSz="914400"><a:lnSpc><a:spcPct val="90000"/></a:lnSpc><a:buNone/>'
        '<a:defRPr sz="3200" b="1" kern="1200">' + font.format("tx1", "j", "j", "j")
        + f"</a:defRPr></a:lvl1pPr></p:titleStyle><p:bodyStyle>{lvls}</p:bodyStyle><p:otherStyle/></p:txStyles></p:sldMaster>")
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels(
        [(f"rId{n}", "slideLayout", f"../slideLayouts/slideLayout{n}.xml") for n in (1, 2, 3)]
        + [("rId4", "theme", "../theme/theme1.xml")])
    colors = [("dk1", _INK), ("lt1", "FFFFFF"), ("dk2", "33475B"), ("lt2", _SOFT), ("accent1", _ACCENT),
              ("accent2", "D9822B"), ("accent3", "2E8B6F"), ("accent4", "8257A8"), ("accent5", "C2413B"),
              ("accent6", "5B6B7B"), ("hlink", "0563C1"), ("folHlink", "6B4C9A")]
    face = '<a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
    flat = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    parts["ppt/theme/theme1.xml"] = (
        _HEAD + '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Aura"><a:themeElements><a:clrScheme name="Aura">'
        + "".join(f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k, v in colors)
        + f'</a:clrScheme><a:fontScheme name="Aura"><a:majorFont>{face}</a:majorFont><a:minorFont>{face}</a:minorFont></a:fontScheme>'
        f'<a:fmtScheme name="Aura"><a:fillStyleLst>{flat * 3}</a:fillStyleLst><a:lnStyleLst>'
        + "".join(f'<a:ln w="{w}">{flat}</a:ln>' for w in (6350, 12700, 19050))
        + f"</a:lnStyleLst><a:effectStyleLst>{'<a:effectStyle><a:effectLst/></a:effectStyle>' * 3}</a:effectStyleLst>"
        f"<a:bgFillStyleLst>{flat * 3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>")
    parts["ppt/presentation.xml"] = (
        _HEAD + f'<p:presentation {_PNS}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rIdM"/></p:sldMasterIdLst><p:sldIdLst>'
        + "".join(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>' for n in range(1, len(slides) + 1))
        + f'</p:sldIdLst><p:sldSz cx="{960 * _EMU}" cy="{540 * _EMU}"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    parts["ppt/_rels/presentation.xml.rels"] = _rels(
        [("rIdM", "slideMaster", "slideMasters/slideMaster1.xml"), ("rIdT", "theme", "theme/theme1.xml")]
        + [(f"rId{n}", "slide", f"slides/slide{n}.xml") for n in range(1, len(slides) + 1)])
    # The master and its layouts share one run of ids: the master's own must differ
    parts["ppt/slideMasters/slideMaster1.xml"] = re.sub(
        r'(<p:sldLayoutId id=")(\d+)', lambda m: m[1] + str(int(m[2]) + 10), parts["ppt/slideMasters/slideMaster1.xml"])
    types.update({"ppt/presentation.xml": "presentationml.presentation.main",
                  "ppt/slideMasters/slideMaster1.xml": "presentationml.slideMaster",
                  "ppt/theme/theme1.xml": "theme"})
    said = f"{len(slides)} slide{'s' * (len(slides) != 1)}"
    if full:
        said += (f"; slide {', '.join(map(str, sorted(set(full))))} has more than fits — shorten it or "
                 "split it in two, and make the file again")
    return _pack(parts, types, "ppt/presentation.xml"), said


# -------------------------------------------------------------------- tool --
def make(root: Path, shadow: Path, args: dict, mediator=None) -> str:
    from . import fs
    rel = str(args.get("path") or "")
    p = fs._resolve_in_root(root, rel)
    kind = KINDS.get(p.suffix.lower())
    if not kind:
        raise ValueError("path must end in .docx (Word), .xlsx (Excel) or .pptx (PowerPoint)")
    if mediator is not None:
        fs._check_locked(mediator, root, p)
    mine = getattr(mediator, "_office_made", None)
    if mine is None:
        mine = set()
        if mediator is not None:
            mediator._office_made = mine
    if p.exists() and str(p) not in mine and args.get("replace") is not True:
        raise ValueError(f"{rel} already exists — nothing was written. This tool makes the whole file new "
                         "(pictures, comments and styles in the old one would be gone). Use another "
                         "name, or replace=true if the user wants the old one replaced")

    def read_csv(name: str) -> list[list[str]]:
        q = fs._resolve_in_root(root, name, read=True)
        if q.suffix.lower() not in (".csv", ".tsv"):
            raise ValueError("from_csv takes a .csv or .tsv file")
        if not q.is_file():
            raise fs._missing(root, name)
        from .readers import decode
        t, _ = decode(q.read_bytes())
        line = t.split("\n", 1)[0]
        sep = "\t" if q.suffix.lower() == ".tsv" else max(",;\t", key=line.count)
        rows = list(csv.reader(io.StringIO(t, newline=""), delimiter=sep))
        while rows and not any(c.strip() for c in rows[-1]):
            rows.pop()
        return rows
    if kind == "Excel":
        data, said = _xlsx(_sheets_of(args.get("sheets"), read_csv))
    else:
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"a {kind} file needs text (simple markdown)")
        paper = "letter" if str(args.get("paper")).lower() == "letter" else "a4"
        data, said = _docx(text, paper) if kind == "Word" else _pptx(text)
    snap = fs._snapshot(root, p, shadow)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_bytes(data)
    except PermissionError:
        raise ValueError(f"{rel} can't be written — it is probably open in {kind}. Ask the user "
                         "to close it, or use another name") from None
    if p.read_bytes() != data:
        raise Violation(f"make_office_file {rel}: VERIFY-FAIL: the file on disk isn't what was written")
    mine.add(str(p))
    return (f"made {rel} ({kind}, {said})" + (f" [shadow:{snap}]" if snap else " [new file]")
            + " | on disk as written; it opens with the user's own program")


def register(mediator: Mediator, root: Path, dispatch: dict, shadow: Path) -> None:
    mediator.register(ToolSpec("make_office_file", BlastRadius.WRITE, lambda a: None))
    from ..undo_log import tracked
    dispatch["make_office_file"] = tracked(lambda a: make(root, Path(shadow), a, mediator),
                                           root, shadow, mediator)
