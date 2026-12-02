"""
Analisador léxico (lexer).

Transforma o texto digitado numa lista de tokens:

    WORD       palavra (feita de "partes": literais, $VAR, $(cmd), $((expr)), ~)
    OP         operador: | || & && ; ( ) < > >> << <<< &> &>> >& <& >|
    IO_NUMBER  número de descritor colado num redirecionamento (o 2 de 2>arq)
    NEWLINE    fim de linha
    EOF        fim da entrada

As aspas são resolvidas aqui: cada parte de uma palavra lembra se estava entre
aspas, porque isso muda a expansão (aspas impedem glob e divisão em palavras).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from .errors import IncompleteInput, ShellSyntaxError


# --------------------------------------------------------- partes de uma palavra

@dataclass
class Lit:
    """Texto literal. `quoted` = veio de aspas/escape (não sofre glob nem divisão)."""
    text: str
    quoted: bool = False


@dataclass
class Param:
    """Expansão de parâmetro: $NOME, ${NOME}, ${NOME:-padrão}, ${#NOME}, $?, $$..."""
    name: str
    quoted: bool = False
    op: Optional[str] = None
    arg: Optional[list] = None


@dataclass
class CmdSub:
    """Substituição de comando: $(comando) ou `comando`."""
    source: str
    quoted: bool = False


@dataclass
class Arith:
    """Expansão aritmética: $(( expressão ))."""
    parts: list
    quoted: bool = False


@dataclass
class Tilde:
    """~ ou ~usuario no início de uma palavra."""
    user: str = ''


@dataclass
class Word:
    parts: list
    raw: str = ''

    @property
    def is_plain(self):
        """Sem aspas nem expansões: candidata a alias ou palavra reservada."""
        return all(isinstance(p, Lit) and not p.quoted for p in self.parts)

    @property
    def has_quotes(self):
        return any(isinstance(p, Lit) and p.quoted for p in self.parts)

    def literal(self):
        """Texto sem as aspas e sem expandir nada (usado no delimitador de heredoc)."""
        out = []
        for p in self.parts:
            if isinstance(p, Lit):
                out.append(p.text)
            elif isinstance(p, Tilde):
                out.append('~' + p.user)
            elif isinstance(p, Param):
                out.append('$' + p.name)
        return ''.join(out)


@dataclass
class HereDoc:
    """Corpo de um heredoc (<<DELIM). Preenchido quando o lexer chega na linha seguinte."""
    delim: str = ''
    quoted: bool = False
    parts: list = field(default_factory=list)


@dataclass
class Token:
    kind: str
    value: str
    pos: int
    end: int
    word: Optional[Word] = None
    heredoc: Optional[HereDoc] = None


_OPERATORS = ('&>>', '<<<', '&&', '||', '>>', '<<', '&>', '>&', '<&', '>|',
              '|', '&', ';', '(', ')', '<', '>')
_META = frozenset(' \t\n|&;()<>')
_WORD_SPECIAL = frozenset('\'"\\$`') | _META
_IO_NUMBER = re.compile(r'\d+(?=[<>])')
_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_BRACED = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[?$!#@*]')
_SPECIAL_PARAMS = frozenset('?$!#@*0123456789')
_TILDE_USER = re.compile(r'[A-Za-z0-9_.-]*')
_PARAM_OPS = (':-', ':=', ':+', ':?', '-', '=', '+', '?')


class Lexer:
    def __init__(self, text: str):
        self.text = text
        self.n = len(text)
        self.i = 0
        self.tokens: List[Token] = []
        self._pending: List[HereDoc] = []
        self._want_delim: Optional[HereDoc] = None

    # ------------------------------------------------------------ laço principal

    def tokenize(self) -> List[Token]:
        text = self.text
        while True:
            self._skip_blanks()
            if self.i >= self.n:
                break
            start = self.i
            c = text[start]

            if c == '#':                                   # comentário até o fim da linha
                end = text.find('\n', start)
                self.i = self.n if end < 0 else end
                continue

            if c == '\n':
                self.i += 1
                self._want_delim = None
                self.tokens.append(Token('NEWLINE', '\n', start, self.i))
                if self._pending:                           # heredocs começam na linha seguinte
                    self._read_heredoc_bodies()
                continue

            op = self._match_operator()
            if op:
                self.i += len(op)
                tok = Token('OP', op, start, self.i)
                self._want_delim = None
                if op == '<<':
                    tok.heredoc = HereDoc()
                    self._want_delim = tok.heredoc
                self.tokens.append(tok)
                continue

            m = _IO_NUMBER.match(text, start)
            if m:
                self.i = m.end()
                self.tokens.append(Token('IO_NUMBER', m.group(), start, self.i))
                continue

            word = self._read_word()
            tok = Token('WORD', word.raw, start, self.i, word=word)
            if self._want_delim is not None:                # palavra logo após <<
                heredoc, self._want_delim = self._want_delim, None
                heredoc.delim = word.literal()
                heredoc.quoted = word.has_quotes
                self._pending.append(heredoc)
            self.tokens.append(tok)

        if self._pending:
            raise IncompleteInput(f"heredoc: delimitador '{self._pending[0].delim}' não encontrado")
        self.tokens.append(Token('EOF', '', self.n, self.n))
        return self.tokens

    def _skip_blanks(self):
        text = self.text
        while self.i < self.n:
            c = text[self.i]
            if c in ' \t':
                self.i += 1
            elif c == '\\' and self.i + 1 < self.n and text[self.i + 1] == '\n':
                self.i += 2                                 # continuação de linha
            else:
                break

    def _match_operator(self):
        for op in _OPERATORS:
            if self.text.startswith(op, self.i):
                return op
        return None

    # ------------------------------------------------------------ palavras

    def _read_word(self) -> Word:
        text, start = self.text, self.i
        parts = []
        while self.i < self.n:
            c = text[self.i]
            if c in _META:
                break
            if c == "'":                                    # aspas simples: tudo literal
                end = text.find("'", self.i + 1)
                if end < 0:
                    raise IncompleteInput('aspas simples não fechadas')
                parts.append(Lit(text[self.i + 1:end], True))
                self.i = end + 1
            elif c == '"':                                  # aspas duplas: só $ ` \ são especiais
                self.i += 1
                parts.extend(self._read_string('"', '$`"\\\n') or [Lit('', True)])
            elif c == '\\':
                if self.i + 1 >= self.n:
                    raise IncompleteInput('barra invertida no fim da entrada')
                nxt = text[self.i + 1]
                if nxt != '\n':
                    parts.append(Lit(nxt, True))
                self.i += 2
            elif c == '$':
                parts.append(self._read_dollar(False))
            elif c == '`':
                parts.append(self._read_backtick(False))
            elif c == '~' and self.i == start:
                m = _TILDE_USER.match(text, self.i + 1)
                after = m.end()
                if after >= self.n or text[after] == '/' or text[after] in _META:
                    parts.append(Tilde(m.group()))
                    self.i = after
                else:
                    parts.append(Lit('~'))
                    self.i += 1
            else:
                j = self.i
                while j < self.n and text[j] not in _WORD_SPECIAL:
                    j += 1
                parts.append(Lit(text[self.i:j]))
                self.i = j
        return Word(_merge(parts), text[start:self.i])

    def _read_string(self, terminator, escapable):
        """Lê o conteúdo de aspas duplas (ou de um heredoc, se terminator=None)."""
        text = self.text
        parts, buf = [], []

        def flush():
            if buf:
                parts.append(Lit(''.join(buf), True))
                buf.clear()

        while True:
            if self.i >= self.n:
                if terminator is None:
                    break
                raise IncompleteInput('aspas duplas não fechadas')
            c = text[self.i]
            if terminator is not None and c == terminator:
                self.i += 1
                break
            if c == '\\':
                if self.i + 1 >= self.n:
                    if terminator is not None:
                        raise IncompleteInput('aspas duplas não fechadas')
                    buf.append('\\')
                    self.i += 1
                    continue
                nxt = text[self.i + 1]
                if nxt in escapable:
                    if nxt != '\n':
                        buf.append(nxt)
                    self.i += 2
                else:
                    buf.append('\\')
                    self.i += 1
            elif c == '$':
                flush()
                parts.append(self._read_dollar(True))
            elif c == '`':
                flush()
                parts.append(self._read_backtick(True))
            else:
                buf.append(c)
                self.i += 1
        flush()
        return parts

    # ------------------------------------------------------------ expansões com $

    def _read_dollar(self, quoted):
        text, i = self.text, self.i
        nxt = text[i + 1] if i + 1 < self.n else ''

        if text.startswith('$((', i):
            end = self._find_arith_end(i + 3)
            if end < 0:
                raise IncompleteInput('$(( sem ))')
            self.i = end + 2
            return Arith(lex_string(text[i + 3:end]), quoted)

        if nxt == '(':
            end = self._find_close_paren(i + 2)
            if end < 0:
                raise IncompleteInput('$( sem )')
            self.i = end + 1
            return CmdSub(text[i + 2:end], quoted)

        if nxt == '{':
            end = self._find_brace_end(i + 2)
            if end < 0:
                raise IncompleteInput('${ sem }')
            self.i = end + 1
            return self._parse_braced(text[i + 2:end], quoted)

        if nxt.isalpha() or nxt == '_':
            m = _NAME.match(text, i + 1)
            self.i = m.end()
            return Param(m.group(), quoted)

        if nxt and nxt in _SPECIAL_PARAMS:
            self.i = i + 2
            return Param(nxt, quoted)

        self.i = i + 1                                      # $ sozinho é literal
        return Lit('$', quoted)

    def _parse_braced(self, inner, quoted):
        if inner.startswith('#') and len(inner) > 1:        # ${#VAR} = tamanho
            if not _NAME.fullmatch(inner[1:]):
                raise ShellSyntaxError(f'${{{inner}}}: substituição inválida')
            return Param(inner[1:], quoted, '#')
        m = _BRACED.match(inner)
        if not m:
            raise ShellSyntaxError(f'${{{inner}}}: substituição inválida')
        name, rest = m.group(), inner[m.end():]
        if not rest:
            return Param(name, quoted)
        for op in _PARAM_OPS:
            if rest.startswith(op):
                return Param(name, quoted, op, lex_string(rest[len(op):]))
        raise ShellSyntaxError(f'${{{inner}}}: substituição inválida')

    def _read_backtick(self, quoted):
        text = self.text
        j, buf = self.i + 1, []
        while j < self.n:
            c = text[j]
            if c == '\\' and j + 1 < self.n and text[j + 1] in '`\\$':
                buf.append(text[j + 1])
                j += 2
                continue
            if c == '`':
                self.i = j + 1
                return CmdSub(''.join(buf), quoted)
            buf.append(c)
            j += 1
        raise IncompleteInput('crase (`) não fechada')

    def _find_close_paren(self, j):
        """Acha o ')' que fecha um $( ... ), respeitando aspas e parênteses aninhados."""
        text, depth = self.text, 1
        while j < self.n:
            c = text[j]
            if c == '\\':
                j += 2
                continue
            if c == "'":
                k = text.find("'", j + 1)
                if k < 0:
                    return -1
                j = k + 1
                continue
            if c == '"':
                j += 1
                while j < self.n and text[j] != '"':
                    j += 2 if text[j] == '\\' else 1
                j += 1
                continue
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    def _find_arith_end(self, j):
        text, depth = self.text, 0
        while j < self.n:
            c = text[j]
            if c == '(':
                depth += 1
            elif c == ')':
                if depth == 0:
                    return j if text.startswith('))', j) else -1
                depth -= 1
            j += 1
        return -1

    def _find_brace_end(self, j):
        text, depth = self.text, 1
        while j < self.n:
            c = text[j]
            if c == '\\':
                j += 2
                continue
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    # ------------------------------------------------------------ heredoc

    def _read_heredoc_bodies(self):
        text = self.text
        for heredoc in self._pending:
            lines = []
            while True:
                if self.i >= self.n:
                    raise IncompleteInput(f"heredoc: delimitador '{heredoc.delim}' não encontrado")
                nl = text.find('\n', self.i)
                if nl < 0:
                    line, self.i = text[self.i:], self.n
                else:
                    line, self.i = text[self.i:nl], nl + 1
                if line == heredoc.delim:
                    break
                lines.append(line + '\n')
            body = ''.join(lines)
            # <<'EOF' (delimitador com aspas) desliga as expansões dentro do corpo
            heredoc.parts = [Lit(body, True)] if heredoc.quoted else lex_string(body)
        self._pending = []


def lex_string(text):
    """Quebra um texto em partes como se estivesse entre aspas duplas (sem as aspas)."""
    return Lexer(text)._read_string(None, '$`\\\n')


def _merge(parts):
    out = []
    for p in parts:
        if out and isinstance(p, Lit) and isinstance(out[-1], Lit) and out[-1].quoted == p.quoted:
            out[-1] = Lit(out[-1].text + p.text, p.quoted)
        else:
            out.append(p)
    return out


def tokenize(text):
    return Lexer(text).tokenize()
