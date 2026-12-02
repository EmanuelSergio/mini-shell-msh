"""
Expansão de palavras, na ordem do POSIX sh:

  1. chaves        {a,b}  {1..5}           (antes de tudo, só em texto sem aspas)
  2. til           ~  ~usuario
  3. parâmetros    $VAR  ${VAR:-x}  ${#VAR}  $?  $$  $!  $1  "$@"
  4. comandos      $(cmd)  `cmd`           (fork + pipe: roda num processo filho)
  5. aritmética    $(( 2 ** 10 ))          (inteiros como no bash, e também ponto flutuante)
  6. divisão em palavras (só no que veio de expansão sem aspas)
  7. glob          *  ?  [abc]  **/*.py    (recursivo, como o globstar do bash)
"""
from __future__ import annotations

import ast
import glob
import operator
import os
import pwd
import re

from .errors import ExpansionError
from .lexer import Arith, CmdSub, Lit, Param, Tilde, Word

_GLOB_CHARS = re.compile(r'[*?\[]')
_IFS = re.compile(r'[ \t\n]+')


class Expander:
    def __init__(self, shell):
        self.sh = shell

    # ------------------------------------------------------------ API

    def expand_argv(self, words):
        """Lista de palavras -> lista final de argumentos (argv)."""
        argv = []
        for word in words:
            for w in brace_expand_word(word):
                argv.extend(self.expand_word(w))
        return argv

    def expand_string(self, word_or_parts):
        """Expande sem dividir em palavras nem fazer glob (atribuições, alvos de redirecionamento)."""
        parts = word_or_parts.parts if isinstance(word_or_parts, Word) else (word_or_parts or [])
        return ''.join(self.part_value(p) for p in parts)

    # ------------------------------------------------------------ uma palavra

    def expand_word(self, word):
        # Cada campo é uma lista de pedaços (texto, veio_de_aspas). `keep` marca campos
        # que devem existir mesmo vazios (ex.: "" gera um argumento vazio).
        fields, keep = [[]], [False]

        def add(text, quoted):
            fields[-1].append((text, quoted))
            if quoted:
                keep[-1] = True

        def new_field():
            fields.append([])
            keep.append(False)

        for part in word.parts:
            if isinstance(part, Lit):
                add(part.text, part.quoted)
            elif isinstance(part, Tilde):
                add(self.tilde(part.user), True)
            elif isinstance(part, Param) and part.name == '@' and part.op is None and part.quoted:
                for k, arg in enumerate(self.sh.positional):      # "$@": um campo por argumento
                    if k:
                        new_field()
                    add(arg, True)
            else:
                value = self.part_value(part)
                if part.quoted:
                    add(value, True)
                    continue
                for k, chunk in enumerate(_IFS.split(value)):    # divisão em palavras
                    if k:
                        new_field()
                    if chunk:
                        add(chunk, False)

        result = []
        for pieces, kept in zip(fields, keep):
            if not pieces and not kept:
                continue
            text = ''.join(t for t, _ in pieces)
            if any(not q and _GLOB_CHARS.search(t) for t, q in pieces):
                pattern = ''.join(t if not q else glob.escape(t) for t, q in pieces)
                matches = sorted(glob.glob(pattern, recursive=True))
                if matches:
                    result.extend(matches)
                    continue
            result.append(text)            # glob sem resultado fica literal (como no bash)
        return result

    # ------------------------------------------------------------ partes

    def part_value(self, part):
        if isinstance(part, Lit):
            return part.text
        if isinstance(part, Tilde):
            return self.tilde(part.user)
        if isinstance(part, Param):
            return self.param_value(part)
        if isinstance(part, CmdSub):
            return self.sh.command_substitution(part.source)
        if isinstance(part, Arith):
            expr = self.expand_string(part.parts)
            return format_number(arith_eval(expr, self.sh.get_param))
        raise ExpansionError(f'parte desconhecida: {part!r}')

    def tilde(self, user):
        if not user:
            return self.sh.vars.get('HOME') or pwd.getpwuid(os.getuid()).pw_dir
        try:
            return pwd.getpwnam(user).pw_dir
        except KeyError:
            return '~' + user

    def param_value(self, p):
        value = self.sh.get_param(p.name)
        op = p.op
        if op is None:
            return value or ''
        if op == '#':
            return str(len(value or ''))
        missing = value is None or (op.startswith(':') and value == '')
        base = op.lstrip(':')
        if base == '-':
            return self.expand_string(p.arg) if missing else value
        if base == '=':
            if missing:
                value = self.expand_string(p.arg)
                self.sh.set_var(p.name, value)
            return value
        if base == '+':
            return '' if missing else self.expand_string(p.arg)
        if base == '?':
            if missing:
                msg = self.expand_string(p.arg) or 'parâmetro nulo ou não definido'
                raise ExpansionError(f'{p.name}: {msg}')
            return value
        raise ExpansionError(f'operador desconhecido: {op}')


# ================================================================ chaves {a,b} {1..5}

_SEQ_NUM = re.compile(r'(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?$')
_SEQ_CHR = re.compile(r'([A-Za-z])\.\.([A-Za-z])$')
_MAX_BRACE = 100_000


def brace_expand_word(word):
    """Aplica a expansão de chaves nos literais sem aspas de uma palavra."""
    for idx, part in enumerate(word.parts):
        if isinstance(part, Lit) and not part.quoted and '{' in part.text:
            alternatives = brace_expand(part.text)
            if alternatives != [part.text]:
                out = []
                for alt in alternatives:
                    parts = word.parts[:idx] + [Lit(alt)] + word.parts[idx + 1:]
                    out.extend(brace_expand_word(Word(parts, word.raw)))
                return out
    return [word]


def brace_expand(s):
    start = 0
    while True:
        open_at = s.find('{', start)
        if open_at < 0:
            return [s]
        depth, commas, close_at = 0, [], -1
        for j in range(open_at, len(s)):
            c = s[j]
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    close_at = j
                    break
            elif c == ',' and depth == 1:
                commas.append(j)
        if close_at < 0:
            return [s]
        inner = s[open_at + 1:close_at]
        if commas:
            bounds = [open_at] + commas + [close_at]
            alternatives = [s[a + 1:b] for a, b in zip(bounds, bounds[1:])]
        else:
            alternatives = _sequence(inner)
            if alternatives is None:              # {} ou {abc}: não é expansão, segue procurando
                start = open_at + 1
                continue
        prefix, suffixes = s[:open_at], brace_expand(s[close_at + 1:])
        return [prefix + a + b for alt in alternatives for a in brace_expand(alt) for b in suffixes]


def _sequence(inner):
    m = _SEQ_NUM.match(inner)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        step = abs(int(m.group(3) or 1)) or 1
        if abs(b - a) // step > _MAX_BRACE:
            raise ExpansionError('sequência grande demais')
        width = max(len(m.group(1)), len(m.group(2)))
        pad = any(g.lstrip('-').startswith('0') and len(g.lstrip('-')) > 1 for g in m.groups()[:2])
        rng = range(a, b + 1, step) if a <= b else range(a, b - 1, -step)
        return [str(n).zfill(width) if pad else str(n) for n in rng]
    m = _SEQ_CHR.match(inner)
    if m:
        a, b = ord(m.group(1)), ord(m.group(2))
        rng = range(a, b + 1) if a <= b else range(a, b - 1, -1)
        return [chr(c) for c in rng]
    return None


# ================================================================ aritmética $(( ))

_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.LShift: operator.lshift, ast.RShift: operator.rshift,
    ast.BitOr: operator.or_, ast.BitAnd: operator.and_, ast.BitXor: operator.xor,
}
_CMPOPS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}
_TERNARY = re.compile(r'^(.+?)\?(.+):(.+)$', re.S)


def arith_eval(expr, lookup):
    """Avalia uma expressão aritmética com segurança (só números e operadores).

    Usa o parser do próprio Python (módulo ast) e percorre a árvore permitindo
    apenas nós numéricos — nada de eval(). Aceita a sintaxe do C/bash
    (&&, ||, !, a ? b : c) e, diferente do bash, também números com ponto.
    """
    src = expr.replace('&&', ' and ').replace('||', ' or ')
    src = re.sub(r'!(?!=)', ' not ', src)
    m = _TERNARY.match(src)
    if m:
        src = f'({m.group(2)}) if ({m.group(1)}) else ({m.group(3)})'
    try:
        tree = ast.parse(src.strip() or '0', mode='eval')
    except SyntaxError:
        raise ExpansionError(f'expressão aritmética inválida: {expr.strip()}') from None
    return _eval(tree.body, lookup)


def _num(value):
    value = (value or '').strip()
    if not value:
        return 0
    for conv in (lambda v: int(v, 0), int, float):
        try:
            return conv(value)
        except ValueError:
            pass
    return 0


def _eval(node, lookup):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        return _num(lookup(node.id))
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, lookup), _eval(node.right, lookup)
        op = type(node.op)
        if op in (ast.Div, ast.FloorDiv, ast.Mod):
            if b == 0:
                raise ExpansionError('divisão por zero')
            if isinstance(a, int) and isinstance(b, int):
                q = abs(a) // abs(b) * (1 if (a >= 0) == (b >= 0) else -1)   # trunca como em C
                return q if op is not ast.Mod else a - b * q
            return a / b if op is ast.Div else (a // b if op is ast.FloorDiv else a % b)
        if op is ast.Pow:
            if isinstance(b, int) and b < 0 and isinstance(a, int):
                raise ExpansionError('expoente negativo')
            if abs(b) > 10_000:
                raise ExpansionError('expoente grande demais')
            return a ** b
        if op in _BINOPS:
            if op not in (ast.Add, ast.Sub, ast.Mult) and not (isinstance(a, int) and isinstance(b, int)):
                raise ExpansionError('operador de bits exige inteiros')
            return _BINOPS[op](a, b)
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, lookup)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return v
        if isinstance(node.op, ast.Not):
            return int(not v)
        if isinstance(node.op, ast.Invert) and isinstance(v, int):
            return ~v
    if isinstance(node, ast.Compare):
        left = _eval(node.left, lookup)
        for op, right_node in zip(node.ops, node.comparators):
            right = _eval(right_node, lookup)
            if type(op) not in _CMPOPS or not _CMPOPS[type(op)](left, right):
                return 0
            left = right
        return 1
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return int(all(_eval(v, lookup) for v in node.values))
        return int(any(_eval(v, lookup) for v in node.values))
    if isinstance(node, ast.IfExp):
        return _eval(node.body if _eval(node.test, lookup) else node.orelse, lookup)
    raise ExpansionError('operação não permitida em $(( ))')


def format_number(value):
    if isinstance(value, float):
        return f'{value:.12g}'
    return str(value)
