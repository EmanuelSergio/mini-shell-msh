"""
Histórico persistente (~/.msh_history) e expansão de histórico (!!, !n, !-n, !prefixo, !$).

Cada linha do arquivo guarda também o momento, o status de saída e a duração do
comando — é isso que permite o comando `stats` mostrar estatísticas de uso.
"""
from __future__ import annotations

import os
import re
import shlex
import time
from dataclasses import dataclass

from .errors import ShellError


class HistoryError(ShellError):
    pass


@dataclass
class Entry:
    when: float
    status: int
    duration: float
    command: str


def _escape(s):
    return s.replace('\\', '\\\\').replace('\n', '\\n').replace('\t', '\\t')


def _unescape(s):
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m.group(1), m.group(1)), s)


class History:
    def __init__(self, path=None, limit=10_000):
        self.path = path
        self.limit = limit
        self.entries = []

    def __len__(self):
        return len(self.entries)

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except OSError:
            return
        for line in lines[-self.limit:]:
            fields = line.split('\t', 3)
            try:
                when, status, duration, cmd = float(fields[0]), int(fields[1]), float(fields[2]), fields[3]
            except (ValueError, IndexError):
                when, status, duration, cmd = 0.0, 0, 0.0, line   # linha em formato simples
            if cmd:
                self.entries.append(Entry(when, status, duration, _unescape(cmd)))
        if len(lines) > 2 * self.limit:                            # compacta o arquivo
            self._rewrite()

    def add(self, command, status=0, duration=0.0):
        entry = Entry(time.time(), status, duration, command)
        self.entries.append(entry)
        if not self.path:
            return
        try:
            with open(self.path, 'a', encoding='utf-8') as f:
                f.write(f'{int(entry.when)}\t{status}\t{duration:.3f}\t{_escape(command)}\n')
        except OSError:
            pass

    def clear(self):
        self.entries.clear()
        self._rewrite()

    def _rewrite(self):
        if not self.path:
            return
        try:
            with open(self.path, 'w', encoding='utf-8') as f:
                for e in self.entries[-self.limit:]:
                    f.write(f'{int(e.when)}\t{e.status}\t{e.duration:.3f}\t{_escape(e.command)}\n')
        except OSError:
            pass


_NUM = re.compile(r'-?\d+')
_PREFIX = re.compile(r'[A-Za-z_./][^\s;|&()<>]*')


def expand_history(line, history):
    """Expande !!, !n, !-n, !prefixo e !$ fora de aspas. Devolve (linha, mudou?)."""
    if '!' not in line:
        return line, False
    entries = [e.command for e in history.entries]
    out, i, n, quote, changed = [], 0, len(line), None, False
    while i < n:
        c = line[i]
        if quote:
            out.append(c)
            if c == quote:
                quote = None
            i += 1
            continue
        if c in '\'"':
            quote = c
            out.append(c)
            i += 1
            continue
        if c == '\\' and i + 1 < n:
            out.append(line[i:i + 2])
            i += 2
            continue
        if c != '!' or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        rest = line[i + 1:]
        if rest[0] == '!':
            rep, used = _nth(entries, -1, '!!'), 2
        elif rest[0] == '$':
            rep, used = _last_word(_nth(entries, -1, '!$')), 2
        elif _NUM.match(rest):
            num = _NUM.match(rest).group()
            k = int(num)
            rep, used = _nth(entries, k if k < 0 else k - 1, '!' + num), 1 + len(num)
        elif _PREFIX.match(rest):
            prefix = _PREFIX.match(rest).group()
            found = next((e for e in reversed(entries) if e.startswith(prefix)), None)
            if found is None:
                raise HistoryError(f'!{prefix}: evento não encontrado')
            rep, used = found, 1 + len(prefix)
        else:                           # "! cmd", "!=" etc. ficam como estão
            out.append(c)
            i += 1
            continue
        out.append(rep)
        i += used
        changed = True
    return ''.join(out), changed


def _nth(entries, index, spec):
    try:
        if index < 0 and -index <= len(entries) or 0 <= index < len(entries):
            return entries[index]
    except IndexError:
        pass
    raise HistoryError(f'{spec}: evento não encontrado')


def _last_word(command):
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    return words[-1] if words else ''
