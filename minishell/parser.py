"""
Analisador sintático (parser) descendente recursivo.

Gramática (simplificada do POSIX sh):

    programa    := lista EOF
    lista       := e_ou ( (';' | '&' | NEWLINE) e_ou )*
    e_ou        := pipeline ( ('&&' | '||') pipeline )*
    pipeline    := ['time'] ['!'] comando ( '|' comando )*
    comando     := '(' lista ')' redirecionamento*
                 | simples
    simples     := ( ATRIBUIÇÃO | PALAVRA | redirecionamento )+
    redirec.    := [IO_NUMBER] ('<' | '>' | '>>' | '<<' | '<<<' | '&>' | '&>>' | '>&' | '<&' | '>|') PALAVRA

Os aliases são expandidos aqui, trocando o token do nome pelos tokens do valor.
"""
from __future__ import annotations

import re

from .errors import IncompleteInput, ShellSyntaxError
from .lexer import Lexer, Lit, Word
from .nodes import (AndOr, Assignment, CommandList, ListItem, Pipeline, Redirect,
                    SimpleCommand, Subshell)

REDIR_OPS = frozenset({'<', '>', '>>', '<<', '<<<', '&>', '&>>', '>&', '<&', '>|'})
_ASSIGN = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=')


def parse(source, aliases=None):
    tokens = Lexer(source).tokenize()
    return Parser(tokens, source, aliases or {}).parse_program()


class Parser:
    def __init__(self, tokens, source, aliases):
        self.toks = tokens
        self.p = 0
        self.src = source
        self.aliases = aliases
        self.last_end = 0

    # ------------------------------------------------------------ utilitários

    def peek(self):
        return self.toks[self.p]

    def advance(self):
        tok = self.toks[self.p]
        self.p += 1
        self.last_end = tok.end
        return tok

    def at_op(self, *ops):
        tok = self.peek()
        return tok.kind == 'OP' and tok.value in ops

    def at_keyword(self, word):
        tok = self.peek()
        return tok.kind == 'WORD' and tok.word.is_plain and tok.value == word

    def skip_newlines(self):
        while self.peek().kind == 'NEWLINE':
            self.advance()

    def need_more(self, what):
        """Se a entrada acabou onde ainda falta algo, pede mais linhas ao REPL."""
        self.skip_newlines()
        if self.peek().kind == 'EOF':
            raise IncompleteInput(f'esperava {what}')

    def error(self, tok):
        what = {'NEWLINE': 'nova linha', 'EOF': 'fim da entrada'}.get(tok.kind, tok.value)
        raise ShellSyntaxError(f"erro de sintaxe perto de '{what}'")

    def text_from(self, start):
        return self.src[start:self.last_end].strip()

    # ------------------------------------------------------------ gramática

    def parse_program(self):
        lst = self.parse_list(inside_paren=False)
        if self.peek().kind != 'EOF':
            self.error(self.peek())
        return lst

    def parse_list(self, inside_paren):
        items = []
        while True:
            self.skip_newlines()
            tok = self.peek()
            if tok.kind == 'EOF':
                if inside_paren:
                    raise IncompleteInput("esperava ')'")
                break
            if inside_paren and self.at_op(')'):
                break
            node = self.parse_and_or()
            background = False
            if self.at_op('&'):
                self.advance()
                background = True
            elif self.at_op(';'):
                self.advance()
            elif self.peek().kind in ('NEWLINE', 'EOF') or (inside_paren and self.at_op(')')):
                pass
            else:
                self.error(self.peek())
            items.append(ListItem(node, background))
        return CommandList(items)

    def parse_and_or(self):
        start = self.peek().pos
        first = self.parse_pipeline()
        rest = []
        while self.at_op('&&', '||'):
            op = self.advance().value
            self.need_more(f"um comando depois de '{op}'")
            rest.append((op, self.parse_pipeline()))
        return AndOr(first, rest, self.text_from(start))

    def parse_pipeline(self):
        start = self.peek().pos
        timed = negate = False
        if self.at_keyword('time'):
            self.advance()
            timed = True
        if self.at_keyword('!'):
            self.advance()
            negate = True
        commands = [self.parse_command()]
        while self.at_op('|'):
            self.advance()
            self.need_more("um comando depois de '|'")
            commands.append(self.parse_command())
        return Pipeline(commands, negate, timed, self.text_from(start))

    def parse_command(self):
        if self.at_op('('):
            start = self.advance().pos
            body = self.parse_list(inside_paren=True)
            if not self.at_op(')'):
                self.error(self.peek())
            self.advance()
            if not body.items:
                raise ShellSyntaxError("erro de sintaxe perto de ')'")
            redirects = []
            while self.at_redirect():
                redirects.append(self.parse_redirect())
            return Subshell(body, redirects, self.text_from(start))
        return self.parse_simple()

    def parse_simple(self):
        self.expand_alias()
        start = self.peek().pos
        assigns, words, redirects = [], [], []
        while True:
            if self.at_redirect():
                redirects.append(self.parse_redirect())
                continue
            tok = self.peek()
            if tok.kind != 'WORD':
                break
            self.advance()
            assignment = None if words else _as_assignment(tok.word)
            if assignment:
                assigns.append(assignment)
            else:
                words.append(tok.word)
        if not (assigns or words or redirects):
            self.error(self.peek())
        return SimpleCommand(assigns, words, redirects, self.text_from(start))

    def at_redirect(self):
        tok = self.peek()
        return tok.kind == 'IO_NUMBER' or (tok.kind == 'OP' and tok.value in REDIR_OPS)

    def parse_redirect(self):
        fd = None
        if self.peek().kind == 'IO_NUMBER':
            fd = int(self.advance().value)
        op_tok = self.advance()
        target = self.peek()
        if target.kind != 'WORD':
            self.error(target)
        self.advance()
        return Redirect(fd, op_tok.value, target.word, op_tok.heredoc)

    # ------------------------------------------------------------ aliases

    def expand_alias(self):
        """Troca um nome de alias (na posição de comando) pelos tokens do seu valor."""
        seen = set()
        while True:
            tok = self.peek()
            if (tok.kind != 'WORD' or not tok.word.is_plain
                    or tok.value not in self.aliases or tok.value in seen):
                return
            seen.add(tok.value)
            replacement = Lexer(self.aliases[tok.value]).tokenize()[:-1]    # sem o EOF
            for new in replacement:
                new.pos, new.end = tok.pos, tok.end
            self.toks[self.p:self.p + 1] = replacement


def _as_assignment(word):
    """NOME=valor vira Assignment (só se o NOME= não estiver entre aspas)."""
    first = word.parts[0] if word.parts else None
    if not isinstance(first, Lit) or first.quoted:
        return None
    m = _ASSIGN.match(first.text)
    if not m:
        return None
    rest = first.text[m.end():]
    parts = ([Lit(rest)] if rest else []) + word.parts[1:]
    return Assignment(m.group(1), Word(parts, word.raw[m.end():]))
