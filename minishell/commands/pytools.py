"""
Superpoderes Python: expressões Python como estágios de pipeline.

    ls -l | pyfilter 'int(f[4]) > 1000' | pymap 'f[-1].upper()'
    seq 100 | py 'sum(map(int, lines))'
    py '2 ** 100'

Dentro de um pipeline estes comandos rodam num processo filho criado por fork()
SEM execve: o filho é uma cópia do interpretador Python do shell, lendo do pipe
(fd 0) e escrevendo no próximo (fd 1) — exatamente como um programa externo faria.
"""
import collections
import datetime
import itertools
import json
import math
import os
import random
import re
import shlex
import statistics
import time

from .. import colors
from ..errors import BuiltinError
from . import builtin

CAT = 'Superpoderes Python'


def _namespace(sh, **extra):
    def _print(*args, sep=' ', end='\n', **_):
        sh.out(sep.join(str(a) for a in args) + end)

    ns = {
        'math': math, 'json': json, 're': re, 'os': os, 'random': random,
        'datetime': datetime, 'statistics': statistics, 'itertools': itertools,
        'Counter': collections.Counter, 'env': sh.vars, 'print': _print,
        'sh': lambda cmd: sh.command_substitution(cmd),      # sh('ls') -> saída do comando
    }
    ns.update(extra)
    return ns


def _fmt_item(item):
    if isinstance(item, (list, tuple)):
        return '\t'.join(str(x) for x in item)
    return str(item)


def _emit(sh, value, one_line=False):
    if value is None:
        return
    if one_line and isinstance(value, (list, tuple)):    # pymap 'f[0], f[4]' -> uma linha
        sh.out(' '.join(str(v) for v in value) + '\n')
        return
    if isinstance(value, (str, int, float, complex, bool)):
        sh.out(f'{value}\n')
    elif isinstance(value, (bytes, bytearray)):
        sh.out(bytes(value))
    elif isinstance(value, dict):
        sh.out(json.dumps(value, indent=2, ensure_ascii=False, default=str) + '\n')
    elif hasattr(value, '__iter__'):
        for item in value:
            sh.out(_fmt_item(item) + '\n')
    else:
        sh.out(f'{value}\n')


def _read_stdin():
    if colors.isatty(0):
        return ''
    chunks = []
    while True:
        data = os.read(0, 65536)
        if not data:
            break
        chunks.append(data)
    return b''.join(chunks).decode('utf-8', 'replace')


def _compile(code, mode):
    try:
        return compile(code, f'<{mode}>', 'eval')
    except SyntaxError as e:
        raise BuiltinError(f'sintaxe Python inválida: {e.msg}') from None


def _lines_from_stdin():
    with open(0, 'r', encoding='utf-8', errors='replace', closefd=False) as f:
        for line in f:
            yield line.rstrip('\n')


@builtin('py', "py 'expressão'",
         'avalia Python; com pipe na entrada, `text` e `lines` trazem o conteúdo', CAT)
def b_py(sh, argv):
    code = ' '.join(argv[1:])
    if not code.strip():
        raise BuiltinError("uso: py 'expressão'   ex.: seq 10 | py 'sum(map(int, lines))'", 2)
    text = _read_stdin()
    if text.endswith('\n'):
        text = text[:-1]
    ns = _namespace(sh, text=text, lines=text.splitlines())
    try:
        try:
            compiled = compile(code, '<py>', 'eval')
        except SyntaxError:
            exec(compile(code, '<py>', 'exec'), ns)          # permite comandos (for, import...)
            return 0
        _emit(sh, eval(compiled, ns))
    except BrokenPipeError:
        raise
    except BuiltinError:
        raise
    except SyntaxError as e:
        raise BuiltinError(f'sintaxe Python inválida: {e.msg}') from None
    except Exception as e:  # noqa: BLE001 - erro do código do usuário
        raise BuiltinError(f'{type(e).__name__}: {e}') from None
    return 0


@builtin('pymap', "pymap 'expressão'",
         'transforma cada linha: x = linha, f = x.split(), i = índice. Ex.: ls | pymap x.upper()', CAT)
def b_pymap(sh, argv):
    code = _compile(' '.join(argv[1:]) or 'x', 'pymap')
    ns = _namespace(sh)
    for i, x in enumerate(_lines_from_stdin()):
        ns.update(x=x, f=x.split(), i=i)
        try:
            _emit(sh, eval(code, ns), one_line=True)
        except BrokenPipeError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BuiltinError(f'linha {i + 1}: {type(e).__name__}: {e}') from None
    return 0


@builtin('pyfilter', "pyfilter 'condição'",
         "mantém as linhas em que a condição é verdadeira. Ex.: ls -l | pyfilter 'int(f[4]) > 1000'", CAT)
def b_pyfilter(sh, argv):
    code = _compile(' '.join(argv[1:]) or 'x', 'pyfilter')
    ns = _namespace(sh)
    kept = 0
    for i, x in enumerate(_lines_from_stdin()):
        ns.update(x=x, f=x.split(), i=i)
        try:
            ok = eval(code, ns)
        except (IndexError, ValueError, KeyError, TypeError):
            ok = False                               # linha que não se encaixa: descarta
        except Exception as e:  # noqa: BLE001
            raise BuiltinError(f'linha {i + 1}: {type(e).__name__}: {e}') from None
        if ok:
            kept += 1
            sh.out(x + '\n')
    return 0 if kept else 1


# ============================================================ stats

_SPARK = '▁▂▃▄▅▆▇█'


def _first_word(command):
    try:
        words = shlex.split(command, comments=True)
    except ValueError:
        words = command.split()
    for w in words:
        if not re.match(r'[A-Za-z_][A-Za-z0-9_]*=', w) and w not in ('time', '!', 'sudo'):
            return w
    return words[0] if words else '?'


def _dur(seconds):
    if seconds < 1:
        return f'{seconds * 1000:.0f}ms'
    if seconds < 60:
        return f'{seconds:.1f}s'
    return f'{int(seconds // 60)}m{int(seconds % 60):02d}s'


@builtin('stats', 'stats', 'estatísticas do seu histórico: comandos mais usados, falhas, lentos, horários', CAT)
def b_stats(sh, argv):
    entries = sh.history.entries
    paint = colors.painter(1)
    if not entries:
        sh.out('histórico vazio — use o shell um pouco e tente de novo\n')
        return 0
    total = len(entries)
    failed = sum(1 for e in entries if e.status != 0)
    total_time = sum(e.duration for e in entries)
    sh.out(paint(f'{total} comandos', 'bold') + f' · {100 * (total - failed) / total:.0f}% com sucesso'
           + f' · {_dur(total_time)} executando\n\n')

    counts = collections.Counter(_first_word(e.command) for e in entries).most_common(10)
    top = counts[0][1]
    sh.out(paint('Mais usados', 'bold', 'yellow') + '\n')
    for name, n in counts:
        bar = '█' * max(1, round(24 * n / top))
        sh.out(f'  {name:<14} {paint(bar, "cyan")} {n}\n')

    fails = collections.Counter(_first_word(e.command) for e in entries if e.status != 0).most_common(5)
    if fails:
        sh.out('\n' + paint('Mais falharam', 'bold', 'yellow') + '\n')
        for name, n in fails:
            sh.out(f'  {name:<14} {paint(str(n), "red")} falha(s)\n')

    slow = sorted((e for e in entries if e.duration > 0), key=lambda e: -e.duration)[:5]
    if slow:
        sh.out('\n' + paint('Mais lentos', 'bold', 'yellow') + '\n')
        for e in slow:
            cmd = e.command.replace('\n', ' ')
            sh.out(f'  {_dur(e.duration):>8}  {cmd[:60]}\n')

    hours = [0] * 24
    for e in entries:
        if e.when:
            hours[time.localtime(e.when).tm_hour] += 1
    if any(hours):
        peak = max(hours)
        spark = ''.join(_SPARK[min(7, int(7 * h / peak))] if h else ' ' for h in hours)
        sh.out('\n' + paint('Atividade por hora', 'bold', 'yellow') + '\n')
        sh.out(f'  {paint(spark, "green")}\n  0h    6h    12h   18h  23h\n')
    return 0
