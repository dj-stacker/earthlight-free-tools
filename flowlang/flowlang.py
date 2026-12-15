#!/usr/bin/env python3
"""
FlowLang 0.1.0

FlowLang is a small programming language that reads like plain English. A
program is a set of named "flows", each made of "steps" whose names are
ordinary English phrases, followed by a short block of code. It has
variables, lists, dictionaries, functions, if/else, loops, assertions and
fallbacks, plus built-in AI-style commands (summarize, classify, ask,
extract, translate, ner, embed). In this release the AI commands are
offline stand-ins that only show what they would do, so nothing is sent
anywhere. This file is the complete interpreter.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media
Productions. MIT licence: see LICENSE.

Requirements:
    Python 3.10 or later. Standard library only; no packages to install.

How to run:
    python3 flowlang.py --demo          # run the built-in demo
    python3 flowlang.py script.fl       # run a FlowLang script
    python3 flowlang.py examples.fl     # run the 14 included examples
    python3 flowlang.py --version       # print the version

Language features in this build:
    - flow / step / do
    - config block
    - variable assignment (str, int, float, bool, list, dict)
    - arithmetic (+ - * /) and string joining with +
    - function calls (plugins)
    - if / else
    - loop ... in ...
    - define / return
    - emit / assert / fallback
    - parallel (runs its steps one after another in this release)
    - AI plugin stand-ins (summarize, classify, ask, extract, translate, ner, embed)
"""

import sys
import re
import json
import os
from typing import Any, Optional

VERSION = "0.1.0"


# ─────────────────────────────────────────────────────────────────────────────
# TOKENS
# ─────────────────────────────────────────────────────────────────────────────

TK_FLOW     = "FLOW"
TK_STEP     = "STEP"
TK_DO       = "DO"
TK_CONFIG   = "CONFIG"
TK_DEFINE   = "DEFINE"
TK_RETURN   = "RETURN"
TK_IF       = "IF"
TK_ELSE     = "ELSE"
TK_LOOP     = "LOOP"
TK_IN       = "IN"
TK_PARALLEL = "PARALLEL"
TK_EXPECT   = "EXPECT"
TK_EMIT     = "EMIT"
TK_ASSERT   = "ASSERT"
TK_FALLBACK = "FALLBACK"
TK_TRUE     = "TRUE"
TK_FALSE    = "FALSE"
TK_IDENT    = "IDENT"
TK_NUMBER   = "NUMBER"
TK_STRING   = "STRING"
TK_EQ       = "EQ"
TK_EQEQ     = "EQEQ"
TK_NEQ      = "NEQ"
TK_GTE      = "GTE"
TK_LTE      = "LTE"
TK_GT       = "GT"
TK_LT       = "LT"
TK_PLUS     = "PLUS"
TK_MINUS    = "MINUS"
TK_STAR     = "STAR"
TK_SLASH    = "SLASH"
TK_LPAREN   = "LPAREN"
TK_RPAREN   = "RPAREN"
TK_LBRACKET = "LBRACKET"
TK_RBRACKET = "RBRACKET"
TK_LBRACE   = "LBRACE"
TK_RBRACE   = "RBRACE"
TK_COLON    = "COLON"
TK_COMMA    = "COMMA"
TK_DOT      = "DOT"
TK_NEWLINE  = "NEWLINE"
TK_INDENT   = "INDENT"
TK_DEDENT   = "DEDENT"
TK_EOF      = "EOF"
TK_PHRASE   = "PHRASE"    # Multi-word English phrase after step:


KEYWORDS = {
    "flow": TK_FLOW, "step": TK_STEP, "do": TK_DO,
    "config": TK_CONFIG, "define": TK_DEFINE, "return": TK_RETURN,
    "if": TK_IF, "else": TK_ELSE, "loop": TK_LOOP, "in": TK_IN,
    "parallel": TK_PARALLEL, "expect": TK_EXPECT, "emit": TK_EMIT,
    "assert": TK_ASSERT, "fallback": TK_FALLBACK,
    "true": TK_TRUE, "false": TK_FALSE,
}


class Token:
    def __init__(self, kind, value, line):
        self.kind  = kind
        self.value = value
        self.line  = line

    def __repr__(self):
        return f"Token({self.kind}, {self.value!r}, line={self.line})"


# ─────────────────────────────────────────────────────────────────────────────
# LEXER
# ─────────────────────────────────────────────────────────────────────────────

class LexError(Exception): pass


class Lexer:
    """
    Converts FlowLang source text into a token stream with INDENT/DEDENT.
    Indentation is 4-space or tab-normalized to 4 spaces.
    """

    def __init__(self, source: str):
        self.source = source
        self.lines  = source.splitlines()
        self.tokens: list[Token] = []
        self._tokenize()

    def _tokenize(self):
        indent_stack = [0]
        after_step_colon = False  # next content is an English phrase

        for lineno, raw_line in enumerate(self.lines, 1):
            line = raw_line.rstrip()
            if not line or line.lstrip().startswith("#"):
                continue

            # Measure indentation
            stripped = line.lstrip()
            spaces   = len(line) - len(stripped)

            # INDENT / DEDENT
            current_indent = indent_stack[-1]
            if spaces > current_indent:
                indent_stack.append(spaces)
                self.tokens.append(Token(TK_INDENT, spaces, lineno))
            elif spaces < current_indent:
                while indent_stack[-1] > spaces:
                    indent_stack.pop()
                    self.tokens.append(Token(TK_DEDENT, indent_stack[-1], lineno))

            # Tokenize the rest of the line
            pos = spaces
            while pos < len(line):
                ch = line[pos]

                # Skip whitespace
                if ch in " \t":
                    pos += 1
                    continue

                # Comment
                if ch == "#":
                    break

                # String literal
                if ch in ('"', "'"):
                    quote = ch
                    pos  += 1
                    start = pos
                    while pos < len(line) and line[pos] != quote:
                        pos += 1
                    val = line[start:pos]
                    pos += 1
                    self.tokens.append(Token(TK_STRING, val, lineno))
                    continue

                # Number
                if ch.isdigit() or (ch == "-" and pos + 1 < len(line) and line[pos+1].isdigit()):
                    start = pos
                    if ch == "-":
                        pos += 1
                    while pos < len(line) and (line[pos].isdigit() or line[pos] == "."):
                        pos += 1
                    raw = line[start:pos]
                    val = float(raw) if "." in raw else int(raw)
                    self.tokens.append(Token(TK_NUMBER, val, lineno))
                    continue

                # Two-char operators
                two = line[pos:pos+2]
                if two == "==":
                    self.tokens.append(Token(TK_EQEQ, "==", lineno)); pos += 2; continue
                if two == "!=":
                    self.tokens.append(Token(TK_NEQ,  "!=", lineno)); pos += 2; continue
                if two == ">=":
                    self.tokens.append(Token(TK_GTE,  ">=", lineno)); pos += 2; continue
                if two == "<=":
                    self.tokens.append(Token(TK_LTE,  "<=", lineno)); pos += 2; continue

                # Single-char operators / punctuation
                singles = {
                    "=": TK_EQ, ">": TK_GT, "<": TK_LT,
                    "+": TK_PLUS, "-": TK_MINUS, "*": TK_STAR, "/": TK_SLASH,
                    "(": TK_LPAREN, ")": TK_RPAREN,
                    "[": TK_LBRACKET, "]": TK_RBRACKET,
                    "{": TK_LBRACE, "}": TK_RBRACE,
                    ":": TK_COLON, ",": TK_COMMA, ".": TK_DOT,
                }
                if ch in singles:
                    self.tokens.append(Token(singles[ch], ch, lineno))
                    pos += 1
                    # After "step" + ":" + whitespace, rest of line is a phrase
                    if singles[ch] == TK_COLON:
                        prev_kinds = [t.kind for t in self.tokens[-5:] if t.kind not in (TK_INDENT, TK_DEDENT)]
                        if len(prev_kinds) >= 2 and prev_kinds[-2] == TK_STEP:
                            rest = line[pos:].strip()
                            if rest:
                                self.tokens.append(Token(TK_PHRASE, rest, lineno))
                                break
                    continue

                # Identifier / keyword
                if ch.isalpha() or ch == "_":
                    start = pos
                    while pos < len(line) and (line[pos].isalnum() or line[pos] == "_"):
                        pos += 1
                    word = line[start:pos]
                    kind = KEYWORDS.get(word, TK_IDENT)
                    self.tokens.append(Token(kind, word, lineno))
                    continue

                raise LexError(f"Unexpected character {ch!r} at line {lineno}")

            self.tokens.append(Token(TK_NEWLINE, "\n", lineno))

        # Close all remaining indents
        while len(indent_stack) > 1:
            indent_stack.pop()
            self.tokens.append(Token(TK_DEDENT, indent_stack[-1], 0))

        self.tokens.append(Token(TK_EOF, None, 0))


# ─────────────────────────────────────────────────────────────────────────────
# AST NODES
# ─────────────────────────────────────────────────────────────────────────────

class Node:
    pass

class Program(Node):
    def __init__(self, body):
        self.body = body  # list of ConfigBlock | FlowBlock | DefineBlock

class ConfigBlock(Node):
    def __init__(self, pairs):
        self.pairs = pairs  # dict str -> Any

class FlowBlock(Node):
    def __init__(self, name, steps):
        self.name  = name
        self.steps = steps  # list of StepBlock | ParallelBlock

class StepBlock(Node):
    def __init__(self, phrase, expect, body, fallback=None):
        self.phrase   = phrase
        self.expect   = expect
        self.body     = body     # list of statements
        self.fallback = fallback # list of statements or None

class ParallelBlock(Node):
    def __init__(self, steps):
        self.steps = steps

class DefineBlock(Node):
    def __init__(self, name, params, body):
        self.name   = name
        self.params = params
        self.body   = body

class Assignment(Node):
    def __init__(self, target, value):
        self.target = target
        self.value  = value

class Call(Node):
    def __init__(self, func, args, kwargs):
        self.func   = func
        self.args   = args
        self.kwargs = kwargs

class AttrCall(Node):
    def __init__(self, obj, method, args, kwargs):
        self.obj    = obj
        self.method = method
        self.args   = args
        self.kwargs = kwargs

class IfStmt(Node):
    def __init__(self, condition, then_body, else_body):
        self.condition = condition
        self.then_body = then_body
        self.else_body = else_body

class LoopStmt(Node):
    def __init__(self, var, iterable, body):
        self.var      = var
        self.iterable = iterable
        self.body     = body

class EmitStmt(Node):
    def __init__(self, value):
        self.value = value

class AssertStmt(Node):
    def __init__(self, condition, message):
        self.condition = condition
        self.message   = message

class ReturnStmt(Node):
    def __init__(self, value):
        self.value = value

class BinOp(Node):
    def __init__(self, op, left, right):
        self.op    = op
        self.left  = left
        self.right = right

class Comparison(Node):
    def __init__(self, op, left, right):
        self.op    = op
        self.left  = left
        self.right = right

class Literal(Node):
    def __init__(self, value):
        self.value = value

class Identifier(Node):
    def __init__(self, name):
        self.name = name

class ListLiteral(Node):
    def __init__(self, elements):
        self.elements = elements

class DictLiteral(Node):
    def __init__(self, pairs):
        self.pairs = pairs  # list of (key_expr, val_expr)

class IndexAccess(Node):
    def __init__(self, obj, index):
        self.obj   = obj
        self.index = index

class AttrAccess(Node):
    def __init__(self, obj, attr):
        self.obj  = obj
        self.attr = attr


# ─────────────────────────────────────────────────────────────────────────────
# PARSER
# ─────────────────────────────────────────────────────────────────────────────

class ParseError(Exception): pass


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = [t for t in tokens if t.kind != TK_NEWLINE]  # strip bare newlines
        self.pos    = 0

    def peek(self, offset=0) -> Token:
        idx = self.pos + offset
        if idx < len(self.tokens):
            return self.tokens[idx]
        return Token(TK_EOF, None, -1)

    def consume(self, kind=None) -> Token:
        t = self.tokens[self.pos]
        if kind and t.kind != kind:
            raise ParseError(f"Expected {kind} but got {t.kind} ({t.value!r}) at line {t.line}")
        self.pos += 1
        return t

    def match(self, *kinds) -> bool:
        return self.peek().kind in kinds

    def skip_while(self, *kinds):
        while self.peek().kind in kinds:
            self.pos += 1

    # ── Top level ─────────────────────────────────────────────────────────────

    def parse(self) -> Program:
        body = []
        self.skip_while(TK_NEWLINE, TK_INDENT, TK_DEDENT)
        while not self.match(TK_EOF):
            if self.match(TK_CONFIG):
                body.append(self.parse_config())
            elif self.match(TK_FLOW):
                body.append(self.parse_flow())
            elif self.match(TK_DEFINE):
                body.append(self.parse_define())
            else:
                t = self.peek()
                raise ParseError(f"Unexpected token {t.kind} ({t.value!r}) at top level, line {t.line}")
            self.skip_while(TK_NEWLINE, TK_DEDENT)
        return Program(body)

    # ── Config ────────────────────────────────────────────────────────────────

    def parse_config(self) -> ConfigBlock:
        self.consume(TK_CONFIG)
        self.consume(TK_COLON)
        self.consume(TK_INDENT)
        pairs = {}
        while not self.match(TK_DEDENT, TK_EOF):
            self.skip_while(TK_NEWLINE)
            if self.match(TK_DEDENT, TK_EOF):
                break
            key = self.consume(TK_IDENT).value
            self.consume(TK_EQ)
            val = self.parse_expr()
            pairs[key] = val
        self.skip_while(TK_DEDENT)
        return ConfigBlock(pairs)

    # ── Flow ──────────────────────────────────────────────────────────────────

    def parse_flow(self) -> FlowBlock:
        self.consume(TK_FLOW)
        name = self.consume(TK_IDENT).value
        self.consume(TK_COLON)
        self.consume(TK_INDENT)
        steps = []
        while not self.match(TK_DEDENT, TK_EOF):
            self.skip_while(TK_NEWLINE)
            if self.match(TK_DEDENT, TK_EOF):
                break
            if self.match(TK_STEP):
                steps.append(self.parse_step())
            elif self.match(TK_PARALLEL):
                steps.append(self.parse_parallel())
            else:
                t = self.peek()
                raise ParseError(f"Expected step or parallel in flow, got {t.kind} at line {t.line}")
        self.skip_while(TK_DEDENT)
        return FlowBlock(name, steps)

    def parse_step(self) -> StepBlock:
        self.consume(TK_STEP)
        self.consume(TK_COLON)
        phrase = self.consume(TK_PHRASE).value
        expect = None
        if self.match(TK_EXPECT):
            self.consume(TK_EXPECT)
            self.consume(TK_COLON)
            expect = self.consume(TK_IDENT).value
        self.consume(TK_DO)
        self.consume(TK_COLON)
        body = self.parse_block()
        fallback = None
        if self.match(TK_FALLBACK):
            self.consume(TK_FALLBACK)
            self.consume(TK_COLON)
            fallback = self.parse_block()
        return StepBlock(phrase, expect, body, fallback)

    def parse_parallel(self) -> ParallelBlock:
        self.consume(TK_PARALLEL)
        self.consume(TK_COLON)
        self.consume(TK_INDENT)
        steps = []
        while not self.match(TK_DEDENT, TK_EOF):
            self.skip_while(TK_NEWLINE)
            if self.match(TK_DEDENT, TK_EOF):
                break
            steps.append(self.parse_step())
        self.skip_while(TK_DEDENT)
        return ParallelBlock(steps)

    # ── Define ────────────────────────────────────────────────────────────────

    def parse_define(self) -> DefineBlock:
        self.consume(TK_DEFINE)
        name = self.consume(TK_IDENT).value
        self.consume(TK_LPAREN)
        params = []
        while not self.match(TK_RPAREN):
            params.append(self.consume(TK_IDENT).value)
            if self.match(TK_COMMA):
                self.consume(TK_COMMA)
        self.consume(TK_RPAREN)
        self.consume(TK_COLON)
        body = self.parse_block()
        return DefineBlock(name, params, body)

    # ── Block / statements ────────────────────────────────────────────────────

    def parse_block(self) -> list:
        self.consume(TK_INDENT)
        stmts = []
        while not self.match(TK_DEDENT, TK_EOF):
            self.skip_while(TK_NEWLINE)
            if self.match(TK_DEDENT, TK_EOF):
                break
            stmts.append(self.parse_statement())
        if self.match(TK_DEDENT):
            self.consume(TK_DEDENT)   # consume exactly ONE dedent; do not swallow the parent's
        return stmts

    def parse_statement(self):
        t = self.peek()

        if t.kind == TK_IF:
            return self.parse_if()
        if t.kind == TK_LOOP:
            return self.parse_loop()
        if t.kind == TK_EMIT:
            return self.parse_emit()
        if t.kind == TK_ASSERT:
            return self.parse_assert()
        if t.kind == TK_RETURN:
            self.consume(TK_RETURN)
            val = self.parse_expr()
            return ReturnStmt(val)

        # Assignment or call: look ahead
        if t.kind == TK_IDENT and self.peek(1).kind == TK_EQ:
            return self.parse_assignment()

        # Expression statement (call)
        expr = self.parse_expr()
        return expr

    def parse_if(self) -> IfStmt:
        self.consume(TK_IF)
        cond = self.parse_condition()
        self.consume(TK_COLON)
        then_body = self.parse_block()
        else_body = []
        if self.match(TK_ELSE):
            self.consume(TK_ELSE)
            self.consume(TK_COLON)
            else_body = self.parse_block()
        return IfStmt(cond, then_body, else_body)

    def parse_loop(self) -> LoopStmt:
        self.consume(TK_LOOP)
        var = self.consume(TK_IDENT).value
        self.consume(TK_IN)
        iterable = self.parse_expr()
        self.consume(TK_COLON)
        body = self.parse_block()
        return LoopStmt(var, iterable, body)

    def parse_emit(self) -> EmitStmt:
        self.consume(TK_EMIT)
        self.consume(TK_LPAREN)
        val = self.parse_expr()
        self.consume(TK_RPAREN)
        return EmitStmt(val)

    def parse_assert(self) -> AssertStmt:
        self.consume(TK_ASSERT)
        cond = self.parse_condition()
        msg  = ""
        if self.match(TK_COMMA):
            self.consume(TK_COMMA)
            msg = self.consume(TK_STRING).value
        return AssertStmt(cond, msg)

    def parse_assignment(self) -> Assignment:
        target = self.consume(TK_IDENT).value
        self.consume(TK_EQ)
        value = self.parse_expr()
        return Assignment(target, value)

    def parse_condition(self) -> Node:
        left = self.parse_expr()
        op_map = {
            TK_EQEQ: "==", TK_NEQ: "!=",
            TK_GTE: ">=",  TK_LTE: "<=",
            TK_GT:  ">",   TK_LT:  "<",
        }
        if self.peek().kind in op_map:
            op = op_map[self.consume().kind]
            right = self.parse_expr()
            return Comparison(op, left, right)
        return left  # truthy check

    # ── Expressions ───────────────────────────────────────────────────────────

    def parse_expr(self) -> Node:
        return self.parse_add()

    def parse_add(self) -> Node:
        left = self.parse_mul()
        while self.match(TK_PLUS, TK_MINUS):
            op = self.consume().value
            right = self.parse_mul()
            left = BinOp(op, left, right)
        return left

    def parse_mul(self) -> Node:
        # The lexer and executor already support * and /; this level was missing.
        left = self.parse_primary()
        while self.match(TK_STAR, TK_SLASH):
            op = self.consume().value
            right = self.parse_primary()
            left = BinOp(op, left, right)
        return left

    def parse_primary(self) -> Node:
        t = self.peek()

        if t.kind == TK_NUMBER:
            self.consume()
            return Literal(t.value)

        if t.kind == TK_STRING:
            self.consume()
            return Literal(t.value)

        if t.kind == TK_TRUE:
            self.consume()
            return Literal(True)

        if t.kind == TK_FALSE:
            self.consume()
            return Literal(False)

        if t.kind == TK_LBRACKET:
            return self.parse_list()

        if t.kind == TK_LBRACE:
            return self.parse_dict()

        if t.kind == TK_IDENT:
            name = self.consume(TK_IDENT).value
            node = Identifier(name)

            # Chained: call, dot-access, index
            while True:
                if self.match(TK_LPAREN):
                    args, kwargs = self.parse_args()
                    node = Call(name if isinstance(node, Identifier) else node, args, kwargs)
                    name = None
                elif self.match(TK_DOT):
                    self.consume(TK_DOT)
                    attr = self.consume(TK_IDENT).value
                    if self.match(TK_LPAREN):
                        args, kwargs = self.parse_args()
                        node = AttrCall(node, attr, args, kwargs)
                    else:
                        node = AttrAccess(node, attr)
                elif self.match(TK_LBRACKET):
                    self.consume(TK_LBRACKET)
                    idx = self.parse_expr()
                    self.consume(TK_RBRACKET)
                    node = IndexAccess(node, idx)
                else:
                    break
            return node

        raise ParseError(f"Unexpected token in expression: {t.kind} ({t.value!r}) at line {t.line}")

    def parse_list(self) -> ListLiteral:
        self.consume(TK_LBRACKET)
        elements = []
        while not self.match(TK_RBRACKET):
            elements.append(self.parse_expr())
            if self.match(TK_COMMA):
                self.consume(TK_COMMA)
        self.consume(TK_RBRACKET)
        return ListLiteral(elements)

    def parse_dict(self) -> DictLiteral:
        self.consume(TK_LBRACE)
        pairs = []
        while not self.match(TK_RBRACE):
            key = self.parse_expr()
            self.consume(TK_COLON)
            val = self.parse_expr()
            pairs.append((key, val))
            if self.match(TK_COMMA):
                self.consume(TK_COMMA)
        self.consume(TK_RBRACE)
        return DictLiteral(pairs)

    def parse_args(self):
        self.consume(TK_LPAREN)
        args   = []
        kwargs = {}
        while not self.match(TK_RPAREN):
            # kwarg: ident=expr
            if self.peek().kind == TK_IDENT and self.peek(1).kind == TK_EQ:
                key = self.consume(TK_IDENT).value
                self.consume(TK_EQ)
                val = self.parse_expr()
                kwargs[key] = val
            else:
                args.append(self.parse_expr())
            if self.match(TK_COMMA):
                self.consume(TK_COMMA)
        self.consume(TK_RPAREN)
        return args, kwargs


# ─────────────────────────────────────────────────────────────────────────────
# PLUGIN SYSTEM
# ─────────────────────────────────────────────────────────────────────────────

class Plugin:
    """Base class for all FlowLang plugins."""
    def execute(self, *args, **kwargs) -> Any:
        raise NotImplementedError


class PluginRegistry:
    def __init__(self):
        self._plugins: dict[str, Plugin] = {}

    def register(self, name: str, plugin: Plugin):
        self._plugins[name] = plugin

    def call(self, name: str, *args, **kwargs) -> Any:
        if name not in self._plugins:
            raise RuntimeError(f"Unknown plugin: {name!r}")
        return self._plugins[name].execute(*args, **kwargs)

    def has(self, name: str) -> bool:
        return name in self._plugins


# ── Built-in plugins ─────────────────────────────────────────────────────────

class IOReadPlugin(Plugin):
    def execute(self, path, *a, **kw):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

class IOWritePlugin(Plugin):
    def execute(self, path, content, *a, **kw):
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(content))
        return True

class PrintPlugin(Plugin):
    def execute(self, *args, **kw):
        print(*args)
        return None

class LenPlugin(Plugin):
    def execute(self, obj, *a, **kw):
        return len(obj)

class IntPlugin(Plugin):
    def execute(self, val, *a, **kw):
        return int(val)

class FloatPlugin(Plugin):
    def execute(self, val, *a, **kw):
        return float(val)

class StrPlugin(Plugin):
    def execute(self, val, *a, **kw):
        return str(val)

class SortPlugin(Plugin):
    def execute(self, items, by=None, limit=None, *a, **kw):
        if isinstance(items, list) and items and by and isinstance(items[0], dict):
            items = sorted(items, key=lambda x: x.get(by, 0), reverse=True)
        else:
            items = sorted(items)
        if limit:
            items = items[:int(limit)]
        return items

class RangePlugin(Plugin):
    def execute(self, *args, **kw):
        return list(range(*[int(a) for a in args]))

class ListFilesPlugin(Plugin):
    def execute(self, path, ext=None, *a, **kw):
        import glob
        pattern = os.path.join(path, f"*{ext}" if ext else "*")
        return glob.glob(pattern)

class ReadJsonPlugin(Plugin):
    def execute(self, path, *a, **kw):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

class ReadLinesPlugin(Plugin):
    def execute(self, path, *a, **kw):
        with open(path, "r", encoding="utf-8") as f:
            return [l.strip() for l in f.readlines()]

class ReadCsvPlugin(Plugin):
    def execute(self, path, *a, **kw):
        import csv
        with open(path, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            return list(reader)

class IntersectPlugin(Plugin):
    def execute(self, a, b, *args, **kw):
        return list(set(a) & set(b))

class HasColumnsPlugin(Plugin):
    def execute(self, rows, columns, *a, **kw):
        if not rows:
            return False
        return all(c in rows[0] for c in columns)

class SwapPlugin(Plugin):
    def execute(self, items, i, j, *a, **kw):
        items[i], items[j] = items[j], items[i]
        return items

class HttpGetPlugin(Plugin):
    def execute(self, url, params=None, *a, **kw):
        import urllib.request, urllib.parse
        if params:
            url = url + "?" + urllib.parse.urlencode(
                {k: v for k, v in params.items()}
            )
        with urllib.request.urlopen(url) as resp:
            body = json.loads(resp.read())
            return type("Response", (), {"status": resp.status, "body": _dict_to_obj(body)})()
        

def _dict_to_obj(d):
    if isinstance(d, dict):
        return type("Obj", (), {k: _dict_to_obj(v) for k, v in d.items()})()
    if isinstance(d, list):
        return [_dict_to_obj(i) for i in d]
    return d


# ── AI stub plugins (offline stand-ins; replace execute() to connect a real AI service) ──

class AISummarizePlugin(Plugin):
    """Stub: replace body with real LLM call."""
    def execute(self, text, max_words=100, focus=None, *a, **kw):
        words = str(text).split()[:max_words]
        result = " ".join(words) + ("..." if len(str(text).split()) > max_words else "")
        print(f"  [AI:summarize] → {result[:80]}...")
        return result

class AIClassifyPlugin(Plugin):
    """Stub: returns first option as placeholder."""
    def execute(self, text, options=None, *a, **kw):
        options = options or ["unknown"]
        result = options[0]
        print(f"  [AI:classify] options={options} → {result!r}")
        return result

class AIAskPlugin(Plugin):
    """Stub: echoes prompt."""
    def execute(self, prompt, *a, **kw):
        print(f"  [AI:ask] {prompt!r}")
        return f"[AI response to: {prompt}]"

class AIExtractPlugin(Plugin):
    """Stub: returns empty dict with keys."""
    def execute(self, text, fields=None, *a, **kw):
        fields = fields or []
        result = {f: f"<extracted:{f}>" for f in fields}
        print(f"  [AI:extract] fields={fields} → {result}")
        return result

class AITranslatePlugin(Plugin):
    """Stub."""
    def execute(self, text, target="en", *a, **kw):
        print(f"  [AI:translate] target={target!r}")
        return f"[{target.upper()}] {text}"

class AINERPlugin(Plugin):
    """Stub: returns empty entity list."""
    def execute(self, text, *a, **kw):
        print(f"  [AI:ner] text={str(text)[:40]!r}...")
        return {"entities": []}

class AIEmbedPlugin(Plugin):
    """Stub: returns zero vector."""
    def execute(self, text, *a, **kw):
        return [0.0] * 8


def build_default_registry() -> PluginRegistry:
    reg = PluginRegistry()
    reg.register("read",         IOReadPlugin())
    reg.register("write",        IOWritePlugin())
    reg.register("print",        PrintPlugin())
    reg.register("emit",         PrintPlugin())   # emit goes to stdout in Phase 1
    reg.register("len",          LenPlugin())
    reg.register("int",          IntPlugin())
    reg.register("float",        FloatPlugin())
    reg.register("str",          StrPlugin())
    reg.register("sort",         SortPlugin())
    reg.register("range",        RangePlugin())
    reg.register("list_files",   ListFilesPlugin())
    reg.register("read_json",    ReadJsonPlugin())
    reg.register("read_lines",   ReadLinesPlugin())
    reg.register("read_csv",     ReadCsvPlugin())
    reg.register("intersect",    IntersectPlugin())
    reg.register("has_columns",  HasColumnsPlugin())
    reg.register("swap",         SwapPlugin())
    reg.register("http_get",     HttpGetPlugin())
    # AI plugins
    reg.register("summarize",    AISummarizePlugin())
    reg.register("classify",     AIClassifyPlugin())
    reg.register("ask",          AIAskPlugin())
    reg.register("extract",      AIExtractPlugin())
    reg.register("translate",    AITranslatePlugin())
    reg.register("ner",          AINERPlugin())
    reg.register("embed",        AIEmbedPlugin())
    return reg


# ─────────────────────────────────────────────────────────────────────────────
# EXECUTOR
# ─────────────────────────────────────────────────────────────────────────────

class ReturnSignal(Exception):
    def __init__(self, value):
        self.value = value

class AssertionFailure(Exception): pass


class Scope:
    def __init__(self, parent=None):
        self.vars   = {}
        self.parent = parent
        # Simulated confidence for AI calls
        self.confidence = 1.0

    def get(self, name: str) -> Any:
        if name in self.vars:
            return self.vars[name]
        if self.parent:
            return self.parent.get(name)
        raise NameError(f"Undefined variable: {name!r}")

    def set(self, name: str, value: Any):
        self.vars[name] = value

    def set_global(self, name: str, value: Any):
        scope = self
        while scope.parent:
            scope = scope.parent
        scope.vars[name] = value


class Executor:
    def __init__(self, registry: PluginRegistry, config: dict = None):
        self.registry = registry
        self.config   = config or {}
        self.defines  = {}   # user-defined functions
        self.global_scope = Scope()

    def run(self, program: Program):
        # First pass: collect defines and config
        for node in program.body:
            if isinstance(node, ConfigBlock):
                for k, v in node.pairs.items():
                    self.config[k] = self.eval_expr(v, self.global_scope)
            elif isinstance(node, DefineBlock):
                self.defines[node.name] = node

        # Second pass: execute flows in order
        for node in program.body:
            if isinstance(node, FlowBlock):
                self.run_flow(node)

    def run_flow(self, flow: FlowBlock):
        print(f"\n{'='*50}")
        print(f"  flow: {flow.name}")
        print(f"{'='*50}")
        scope = Scope(parent=self.global_scope)
        for step in flow.steps:
            self.run_step_or_parallel(step, scope)

    def run_step_or_parallel(self, node, scope: Scope):
        if isinstance(node, StepBlock):
            self.run_step(node, scope)
        elif isinstance(node, ParallelBlock):
            # Phase 1: sequential fallback
            for step in node.steps:
                self.run_step(step, scope)

    def run_step(self, step: StepBlock, scope: Scope):
        print(f"\n  step: {step.phrase}")
        try:
            for stmt in step.body:
                self.exec_stmt(stmt, scope)
        except Exception as e:
            if step.fallback:
                print(f"    [fallback triggered: {e}]")
                for stmt in step.fallback:
                    self.exec_stmt(stmt, scope)
            else:
                raise

    def exec_stmt(self, stmt, scope: Scope):
        if isinstance(stmt, Assignment):
            val = self.eval_expr(stmt.value, scope)
            scope.set(stmt.target, val)

        elif isinstance(stmt, EmitStmt):
            val = self.eval_expr(stmt.value, scope)
            print(f"    → emit: {val}")

        elif isinstance(stmt, AssertStmt):
            cond = self.eval_condition(stmt.condition, scope)
            if not cond:
                raise AssertionFailure(stmt.message or "Assertion failed")

        elif isinstance(stmt, ReturnStmt):
            val = self.eval_expr(stmt.value, scope)
            raise ReturnSignal(val)

        elif isinstance(stmt, IfStmt):
            cond = self.eval_condition(stmt.condition, scope)
            body = stmt.then_body if cond else stmt.else_body
            child = Scope(parent=scope)
            for s in body:
                self.exec_stmt(s, child)

        elif isinstance(stmt, LoopStmt):
            iterable = self.eval_expr(stmt.iterable, scope)
            for item in iterable:
                child = Scope(parent=scope)
                child.set(stmt.var, item)
                for s in stmt.body:
                    self.exec_stmt(s, child)

        elif isinstance(stmt, (Call, AttrCall)):
            self.eval_expr(stmt, scope)

        else:
            # Catch-all: evaluate as expression
            self.eval_expr(stmt, scope)

    # ── Expression evaluation ─────────────────────────────────────────────────

    def eval_expr(self, node, scope: Scope) -> Any:
        if isinstance(node, Literal):
            return node.value

        if isinstance(node, Identifier):
            # Special: confidence keyword
            if node.name == "confidence":
                return scope.confidence
            return scope.get(node.name)

        if isinstance(node, ListLiteral):
            return [self.eval_expr(e, scope) for e in node.elements]

        if isinstance(node, DictLiteral):
            result = {}
            for k, v in node.pairs:
                key = self.eval_expr(k, scope)
                val = self.eval_expr(v, scope)
                result[key] = val
            return result

        if isinstance(node, BinOp):
            left  = self.eval_expr(node.left,  scope)
            right = self.eval_expr(node.right, scope)
            if node.op == "+":
                if isinstance(left, str) or isinstance(right, str):
                    return str(left) + str(right)
                return left + right
            if node.op == "-": return left - right
            if node.op == "*": return left * right
            if node.op == "/": return left / right

        if isinstance(node, IndexAccess):
            obj = self.eval_expr(node.obj,   scope)
            idx = self.eval_expr(node.index, scope)
            return obj[idx]

        if isinstance(node, AttrAccess):
            obj = self.eval_expr(node.obj, scope)
            return getattr(obj, node.attr, obj.get(node.attr) if isinstance(obj, dict) else None)

        if isinstance(node, Call):
            func_name = node.func if isinstance(node.func, str) else None
            args   = [self.eval_expr(a, scope) for a in node.args]
            kwargs = {k: self.eval_expr(v, scope) for k, v in node.kwargs.items()}

            # User-defined function
            if func_name and func_name in self.defines:
                return self.call_define(self.defines[func_name], args, kwargs, scope)

            # List method: append / extend
            if func_name == "append":
                # handled as method on object elsewhere
                pass

            # Plugin call
            if func_name and self.registry.has(func_name):
                return self.registry.call(func_name, *args, **kwargs)

            raise RuntimeError(f"Unknown function: {func_name!r}")

        if isinstance(node, AttrCall):
            obj    = self.eval_expr(node.obj, scope)
            args   = [self.eval_expr(a, scope) for a in node.args]
            kwargs = {k: self.eval_expr(v, scope) for k, v in node.kwargs.items()}
            method = getattr(obj, node.method, None)
            if method and callable(method):
                return method(*args, **kwargs)
            raise RuntimeError(f"Unknown method {node.method!r} on {type(obj).__name__}")

        if isinstance(node, Comparison):
            return self.eval_condition(node, scope)

        raise RuntimeError(f"Cannot evaluate node: {type(node).__name__}")

    def eval_condition(self, node, scope: Scope) -> bool:
        if isinstance(node, Comparison):
            left  = self.eval_expr(node.left,  scope)
            right = self.eval_expr(node.right, scope)
            return {
                "==": left == right, "!=": left != right,
                ">=": left >= right, "<=": left <= right,
                ">":  left >  right, "<":  left <  right,
            }[node.op]
        val = self.eval_expr(node, scope)
        return bool(val)

    def call_define(self, define: DefineBlock, args, kwargs, caller_scope: Scope) -> Any:
        fn_scope = Scope(parent=self.global_scope)
        for i, param in enumerate(define.params):
            if i < len(args):
                fn_scope.set(param, args[i])
            elif param in kwargs:
                fn_scope.set(param, kwargs[param])
        try:
            for stmt in define.body:
                self.exec_stmt(stmt, fn_scope)
        except ReturnSignal as r:
            return r.value
        return None


# ─────────────────────────────────────────────────────────────────────────────
# RUNNER
# ─────────────────────────────────────────────────────────────────────────────

def run_source(source: str):
    try:
        lexer   = Lexer(source)
        parser  = Parser(lexer.tokens)
        program = parser.parse()
        reg     = build_default_registry()
        executor = Executor(reg)
        executor.run(program)
    except (LexError, ParseError) as e:
        print(f"[FlowLang Error] {e}")
        sys.exit(1)
    except AssertionFailure as e:
        print(f"[FlowLang Assertion] {e}")
        sys.exit(1)
    except Exception as e:
        print(f"[FlowLang Runtime Error] {type(e).__name__}: {e}")
        raise


# ─────────────────────────────────────────────────────────────────────────────
# DEMO SCRIPT
# ─────────────────────────────────────────────────────────────────────────────

DEMO_SOURCE = """\
config:
    ai_model = "claude-sonnet-4-6"
    temperature = 0.2

define greet(name):
    msg = "Hello, " + name + "!"
    emit(msg)
    return msg

flow demo_pipeline:
    step: greet the team
    do:
        result = greet("FlowLang")

    step: sort a list of numbers
    do:
        data = [5, 3, 8, 1, 9, 2, 7]
        sorted_data = sort(data)
        emit(sorted_data)

    step: classify a document
    expect: str
    do:
        text = "The quarterly earnings exceeded all projections."
        label = classify(text, options=["financial", "legal", "hr"])
        emit(label)

    step: loop and transform
    do:
        items = ["apple", "banana", "cherry"]
        loop item in items:
            upper = ask("Convert to uppercase: " + item)

    step: conditional routing
    do:
        score = 92
        if score >= 90:
            emit("Grade: A")
        else:
            emit("Grade: B or lower")
"""


# ─────────────────────────────────────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Avoid crashes when the console cannot show characters like the arrow.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    if "--version" in sys.argv:
        print(f"FlowLang {VERSION}")
        sys.exit(0)
    if len(sys.argv) < 2 or "--demo" in sys.argv:
        print(f"FlowLang {VERSION}: running built-in demo")
        run_source(DEMO_SOURCE)
    else:
        path = sys.argv[1]
        if not os.path.exists(path):
            print(f"File not found: {path}")
            sys.exit(1)
        with open(path, "r", encoding="utf-8") as f:
            source = f.read()
        run_source(source)
