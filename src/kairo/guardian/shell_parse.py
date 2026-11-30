"""A PowerShell / cmd tokenizer for risk analysis.

This is not a full PowerShell parser; it is a conservative lexer that finds
every *simple command* in a command line, including commands nested in
subexpressions ``$( )``, groups ``( )``, array/hash literals ``@( )`` /
``@{ }``, script blocks ``{ }`` and expandable strings ``"...$(...)..."``.
It understands single/double quotes (``''`` and ``""`` doubling), backtick
escapes and line continuations, cmd caret escapes, the call operators ``&``
and ``.``, statement separators ``;`` ``&&`` ``||`` ``&`` and newlines,
pipelines, redirections, here-strings, line and block comments and the
stop-parsing token ``--%``.

Anything malformed (an unterminated quote, comment, here-string or ``${``)
sets :attr:`Script.broken`, and callers re-analyse a de-quoted copy so a
dangling quote can never hide a later command.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from kairo.guardian._text import fold

MAX_DEPTH = 32
_WS = " \t\r\f\v"
_ASSIGN = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "??="})
_METHOD_RE = re.compile(r"(?:\.|::)\s*([A-Za-z_]\w*)\s*\(")
_STATIC_RE = re.compile(r"\[([\w.`]+)\]\s*::\s*([A-Za-z_]\w*)")
_EXE_SUFFIX = (".exe", ".com")


@dataclass(slots=True)
class Word:
    """One argument after quote removal.

    ``expr`` holds only the unquoted characters (with ``()``/``{}``
    placeholders for nested groups); method calls are looked for there so a
    string such as ``"a.Delete()"`` is not mistaken for code.
    """

    text: str
    expr: str = ""
    quoted: bool = False  # the whole word was one quoted string
    group: bool = False  # contained a nested group or subexpression
    var: bool = False  # started with '$'


@dataclass(slots=True)
class Command:
    """One simple command (a pipeline element)."""

    words: list[Word]
    text: str
    redirects: list[str] = field(default_factory=list)
    invoked: bool = False  # run via the & or . call operator
    pipe_index: int = 0
    statement: int = 0
    depth: int = 0
    mode: str = "ps"
    assigns_env: bool = False

    @property
    def head(self) -> Word | None:
        return self.words[0] if self.words else None

    @property
    def name(self) -> str:
        """Normalised command name; '' for expressions, '<dynamic>' if computed."""
        head = self.head
        if head is None:
            return ""
        if head.group or head.var:
            return "<dynamic>" if self.invoked else ""
        if not self.invoked and (
            head.quoted or head.text[:1] in "[0123456789" or not head.text
        ):
            return ""
        return command_name(head.text)

    @property
    def args(self) -> list[str]:
        return [w.text for w in self.words[1:]]

    @property
    def methods(self) -> list[str]:
        """Method names called anywhere in this command (casefolded)."""
        out: list[str] = []
        for w in self.words:
            if "(" in w.expr:
                out.extend(m.casefold() for m in _METHOD_RE.findall(w.expr))
        return out

    @property
    def statics(self) -> list[tuple[str, str]]:
        """``[Type]::Member`` references as (type, member), casefolded."""
        out: list[tuple[str, str]] = []
        for w in self.words:
            if "::" in w.expr:
                for t, m in _STATIC_RE.findall(w.expr):
                    t = t.replace("`", "").casefold()
                    out.append((t.removeprefix("system."), m.casefold()))
        return out


@dataclass(slots=True)
class Script:
    commands: list[Command]
    broken: bool = False
    too_deep: bool = False


def command_name(text: str) -> str:
    """'C:\\Windows\\System32\\CMD.EXE' -> 'cmd'; 'R^d' -> 'rd'."""
    name = text.replace("^", "").replace("`", "").strip().rstrip(" .")
    name = re.split(r"[\\/]", name)[-1].casefold()
    if name.startswith("@") and len(name) > 1:
        name = name[1:]
    for suffix in _EXE_SUFFIX:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


class _Builder:
    __slots__ = ("buf", "expr", "in_word", "quoted_parts", "plain", "group", "var")

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.buf: list[str] = []
        self.expr: list[str] = []
        self.in_word = False
        self.quoted_parts = 0
        self.plain = False
        self.group = False
        self.var = False


class _Lexer:
    def __init__(self, src: str, mode: str) -> None:
        self.s = src
        self.n = len(src)
        self.i = 0
        self.mode = mode
        self.commands: list[Command] = []
        self.broken = False
        self.too_deep = False
        self.stmt = 0

    # -- nested blocks -----------------------------------------------------
    def block(self, close: str | None, depth: int) -> None:
        s, n, ps = self.s, self.n, self.mode == "ps"
        w = _Builder()
        words: list[Word] = []
        redirects: list[str] = []
        state = {
            "start": self.i,
            "invoked": False,
            "pipe": 0,
            "redir": False,
            "stmt": self.stmt,
        }

        def end_word() -> None:
            if not w.in_word:
                return
            text = "".join(w.buf)
            word = Word(
                text,
                "".join(w.expr),
                w.quoted_parts == 1 and not w.plain and not w.group,
                w.group,
                w.var,
            )
            w.reset()
            if state["redir"]:
                state["redir"] = False
                redirects.append(text)
                return
            if ps and text == "--%" and not word.quoted:
                stop = self.i
                while stop < n and s[stop] not in "\n|":
                    stop += 1
                words.extend(Word(t, t) for t in s[self.i : stop].split())
                self.i = stop
                return
            words.append(word)

        def end_cmd(pipe: bool) -> None:
            end_word()
            if words or redirects:
                text = s[state["start"] : self.i].strip(" \t\r\n;|&")
                self.commands.append(
                    Command(
                        list(words),
                        text,
                        list(redirects),
                        state["invoked"],
                        state["pipe"],
                        state["stmt"],
                        depth,
                        self.mode,
                    )
                )
            words.clear()
            redirects.clear()
            state["invoked"] = False
            state["start"] = self.i
            state["redir"] = False
            if pipe:
                state["pipe"] += 1
            else:
                state["pipe"] = 0
                self.stmt += 1
                state["stmt"] = self.stmt

        def nested(closer: str, placeholder: str) -> None:
            if depth >= MAX_DEPTH:
                self.too_deep = True
                w.buf.append(placeholder[0])
                w.in_word = True
                return
            self.stmt += 1
            self.block(closer, depth + 1)
            self.stmt += 1
            w.buf.append(placeholder)
            w.expr.append(placeholder)
            w.in_word = w.group = w.plain = True

        while self.i < n:
            c = s[self.i]
            if close is not None and c == close:
                self.i += 1
                end_cmd(False)
                return
            nxt = s[self.i + 1] if self.i + 1 < n else "\0"
            if c in _WS:
                self.i += 1
                end_word()
            elif c == "\n" or c == ";":
                self.i += 1
                end_cmd(False)
            elif c == "|":
                self.i += 2 if nxt == "|" else 1
                end_cmd(nxt != "|")
            elif c == "&":
                if nxt == "&":
                    self.i += 2
                    end_cmd(False)
                elif ps and not words and not w.in_word:
                    state["invoked"] = True
                    self.i += 1
                else:
                    self.i += 1
                    end_cmd(False)
            elif c == ">":
                if w.in_word and "".join(w.buf) in ("1", "2", "3", "4", "5", "6", "*"):
                    w.reset()
                end_word()
                self.i += 2 if nxt == ">" else 1
                if self.i + 1 < n and s[self.i] == "&" and s[self.i + 1].isdigit():
                    self.i += 2
                else:
                    state["redir"] = True
            elif ps and c == "<" and nxt == "#":
                end = s.find("#>", self.i + 2)
                if end < 0:
                    self.broken = True
                    self.i = n
                else:
                    self.i = end + 2
            elif ps and c == "#" and not w.in_word:
                while self.i < n and s[self.i] != "\n":
                    self.i += 1
            elif c == "'" and ps:
                self._single(w)
            elif c == "@" and ps and nxt in "\"'" and self._here_start():
                self._here(w, nxt, depth)
            elif c == '"':
                self._double(w, depth)
            elif (c == "`" and ps) or (c == "^" and not ps):
                if nxt == "\n" or (nxt == "\r" and s[self.i + 2 : self.i + 3] == "\n"):
                    self.i += 2 if nxt == "\n" else 3
                else:
                    self._char(w, nxt)
                    self.i += 2
            elif ps and c == "$" and nxt == "(":
                self.i += 2
                if not w.in_word:
                    w.var = True
                nested(")", "$()")
            elif ps and c == "$" and nxt == "{":
                end = s.find("}", self.i + 2)
                if end < 0:
                    self.broken = True
                    end = n - 1
                if not w.in_word:
                    w.var = True
                self._chars(w, s[self.i : end + 1])
                self.i = end + 1
            elif ps and c == "@" and nxt in "({":
                self.i += 2
                nested(")" if nxt == "(" else "}", "@()" if nxt == "(" else "@{}")
            elif c == "(":
                self.i += 1
                nested(")", "()")
            elif ps and c == "{":
                self.i += 1
                nested("}", "{}")
            else:
                if c == "$" and not w.in_word:
                    w.var = True
                self._char(w, c)
                self.i += 1
        end_cmd(False)
        if close is not None:
            self.broken = True

    # -- character helpers -------------------------------------------------
    @staticmethod
    def _char(w: _Builder, c: str) -> None:
        w.buf.append(c)
        w.expr.append(c)
        w.in_word = w.plain = True

    @staticmethod
    def _chars(w: _Builder, text: str) -> None:
        w.buf.append(text)
        w.expr.append(text)
        w.in_word = w.plain = True

    def _single(self, w: _Builder) -> None:
        s, n = self.s, self.n
        self.i += 1
        out: list[str] = []
        while self.i < n:
            c = s[self.i]
            if c == "'":
                if self.i + 1 < n and s[self.i + 1] == "'":
                    out.append("'")
                    self.i += 2
                    continue
                self.i += 1
                break
            out.append(c)
            self.i += 1
        else:
            self.broken = True
        w.buf.append("".join(out))
        w.in_word = True
        w.quoted_parts += 1

    def _double(self, w: _Builder, depth: int) -> None:
        s, n, ps = self.s, self.n, self.mode == "ps"
        self.i += 1
        while self.i < n:
            c = s[self.i]
            if c == '"':
                if ps and self.i + 1 < n and s[self.i + 1] == '"':
                    w.buf.append('"')
                    self.i += 2
                    continue
                self.i += 1
                break
            if ps and c == "`" and self.i + 1 < n:
                w.buf.append(s[self.i + 1])
                self.i += 2
            elif ps and c == "$" and self.i + 1 < n and s[self.i + 1] == "(":
                self.i += 2
                self._sub_in_string(w, depth)
            else:
                w.buf.append(c)
                self.i += 1
        else:
            self.broken = True
        w.in_word = True
        w.quoted_parts += 1

    def _sub_in_string(self, w: _Builder, depth: int) -> None:
        if depth >= MAX_DEPTH:
            self.too_deep = True
            return
        self.stmt += 1
        self.block(")", depth + 1)
        self.stmt += 1
        w.buf.append("$()")
        w.group = True

    def _here_start(self) -> bool:
        rest = self.s[self.i + 2 : self.i + 64]
        return rest.lstrip(" \t").startswith(("\n", "\r\n"))

    def _here(self, w: _Builder, quote: str, depth: int) -> None:
        s = self.s
        body_start = s.index("\n", self.i) + 1
        end = s.find("\n" + quote + "@", body_start - 1)
        if end < 0:
            self.broken = True
            end = self.n
        body = s[body_start:end]
        if quote == '"' and "$(" in body:
            sub = _Lexer(body, "ps")
            sub.stmt = self.stmt + 1
            sub.block(None, depth + 1)
            self.commands.extend(c for c in sub.commands if c.depth > depth + 1)
            self.broken = self.broken or sub.broken
            self.too_deep = self.too_deep or sub.too_deep
            self.stmt = sub.stmt + 1
            w.group = True
        w.buf.append(body)
        w.in_word = True
        w.quoted_parts += 1
        self.i = min(self.n, end + 3)


def parse(src: str, mode: str = "ps", *, depth: int = 0) -> Script:
    """Tokenise *src* (``mode`` is ``"ps"`` or ``"cmd"``). Never raises."""
    lexer = _Lexer(fold(src), mode)
    lexer.block(None, depth)
    for cmd in lexer.commands:
        _strip_assignment(cmd)
    return Script(lexer.commands, lexer.broken, lexer.too_deep)


def _strip_assignment(cmd: Command) -> None:
    """``$x = Get-Item a`` -> command ``Get-Item a``; note ``$env:`` writes."""
    words = cmd.words
    if not words:
        return
    head = words[0]
    if cmd.mode == "cmd":
        if head.text.casefold() in ("rem", "::") or head.text.startswith("::"):
            cmd.words = []
        return
    is_target = head.var or (head.text.startswith("[") and "$" in head.text)
    if not is_target:
        return
    if len(words) > 1 and words[1].text in _ASSIGN and not words[1].quoted:
        cmd.assigns_env = head.text.casefold().startswith(("$env:", "${env:"))
        cmd.words = words[2:]
    elif "=" in head.text and "==" not in head.text and not head.group:
        target, _, tail = head.text.partition("=")
        cmd.assigns_env = target.casefold().startswith(("$env:", "${env:"))
        rest = [Word(tail, tail)] if tail else []
        cmd.words = rest + words[1:]


__all__ = ["Command", "MAX_DEPTH", "Script", "Word", "command_name", "parse"]
