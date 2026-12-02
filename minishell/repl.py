"""Laço interativo (REPL): prompt, leitura com readline, completação e histórico."""
import glob
import os
import time

from . import prompt
from .commands import BUILTINS
from .errors import IncompleteInput, ShellError, ShellExit, ShellSyntaxError
from .history import expand_history
from .parser import parse

try:
    import readline
except ImportError:          # pragma: no cover - Python sem readline
    readline = None


class Completer:
    """Tab completa comandos (1ª palavra), variáveis ($...), jobs (%...) e arquivos."""

    def __init__(self, sh):
        self.sh = sh
        self.matches = []

    def complete(self, text, state):
        if state == 0:
            try:
                self.matches = self._compute(text)
            except Exception:  # noqa: BLE001 - completação nunca pode derrubar o shell
                self.matches = []
        return self.matches[state] if state < len(self.matches) else None

    def _compute(self, text):
        line = readline.get_line_buffer()
        before = line[:readline.get_begidx()].rstrip()
        command_position = not before or before[-1] in '|;&(' or before in ('time', '!')
        if text.startswith('$'):
            return sorted('$' + k for k in self.sh.vars if k.startswith(text[1:]))
        if text.startswith('%'):
            return [f'%{j.id}' for j in self.sh.jobs if f'%{j.id}'.startswith(text)]
        if command_position and '/' not in text and not text.startswith('~'):
            names = set(BUILTINS) | set(self.sh.aliases) | self.sh.path_executables() | {'time'}
            return sorted(n for n in names if n.startswith(text))
        return self._files(text, dirs_only=before in ('cd', 'pushd'))

    def _files(self, text, dirs_only=False):
        home = self.sh.vars.get('HOME', '')
        expanded = home + text[1:] if text.startswith('~') and home else text
        out = []
        for path in sorted(glob.glob(glob.escape(expanded) + '*')):
            shown = text + path[len(expanded):]
            if os.path.isdir(path):
                shown += '/'
            elif dirs_only:
                continue
            out.append(shown)
        return out


def setup_readline(sh):
    if readline is None:
        return
    readline.set_auto_history(False)
    readline.set_completer(Completer(sh).complete)
    readline.set_completer_delims(' \t\n;|&()<>=')
    if 'libedit' in (readline.__doc__ or ''):           # macOS usa libedit em vez do GNU readline
        readline.parse_and_bind('bind ^I rl_complete')
    else:
        readline.parse_and_bind('tab: complete')
    for entry in sh.history.entries[-1000:]:
        readline.add_history(entry.command)


def read_command(sh):
    """Lê um comando completo (pode ocupar várias linhas). Devolve (texto, AST)."""
    sh.out(prompt.header(sh))
    ps = prompt.ps1(sh)
    lines, changed = [], False
    while True:
        try:
            line = input(ps)
        except EOFError:
            if lines:
                raise ShellSyntaxError('erro de sintaxe: fim inesperado da entrada') from None
            raise
        line, ch = expand_history(line, sh.history)
        changed |= ch
        lines.append(line)
        source = '\n'.join(lines)
        try:
            tree = parse(source, sh.aliases)
            break
        except IncompleteInput:
            ps = prompt.ps2(sh)
    if changed:
        sh.err(source + '\n')                           # mostra o comando após !! / !n
    return source, tree


def repl(sh):
    setup_readline(sh)
    code = None
    while code is None:
        sh.notify_jobs()
        try:
            source, tree = read_command(sh)
        except EOFError:
            if sh.jobs.has_stopped() and not sh.warned_stopped:
                sh.warned_stopped = True
                sh.out('\n')
                sh.error('há jobs parados (Ctrl+D de novo para sair mesmo assim)')
                continue
            sh.out('exit\n')
            break
        except KeyboardInterrupt:
            sh.out('\n')
            sh.last_status = 130
            continue
        except ShellSyntaxError as e:
            sh.error(e)
            sh.last_status = 2
            continue
        except ShellError as e:
            sh.error(e)
            sh.last_status = 1
            continue
        if not source.strip():
            continue
        remember = not source.startswith(' ')            # espaço no início: fora do histórico
        if remember and readline is not None:
            n = readline.get_current_history_length()
            if not n or readline.get_history_item(n) != source:
                readline.add_history(source)

        start = time.monotonic()
        try:
            status = sh.run_list(tree)
        except ShellExit as e:
            status = code = e.code
        except KeyboardInterrupt:
            sh.out('\n')
            status = 130
        sh.last_status = status
        sh.last_duration = time.monotonic() - start
        if remember:
            sh.history.add(source, status, sh.last_duration)
        if source.strip() != 'exit':
            sh.warned_stopped = False
    sh.shutdown()
    return sh.last_status if code is None else code
