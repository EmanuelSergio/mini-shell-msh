"""Prompt em duas linhas: usuário@máquina, diretório, branch do git, jobs, tempo e status."""
import getpass
import os
import re
import socket

from . import colors

try:
    _USER = getpass.getuser()
except Exception:  # noqa: BLE001
    _USER = 'usuario'
_HOST = socket.gethostname()
_HOST = '' if re.fullmatch(r'[\d.]+', _HOST) else _HOST.split('.')[0]   # sem nome: não mostra o IP

try:
    import readline
    # O libedit (readline do macOS) não entende os marcadores \001...\002 de texto
    # invisível, então lá a linha de digitação fica sem cor.
    _PROMPT_COLOR = 'libedit' not in (readline.__doc__ or '')
except ImportError:
    _PROMPT_COLOR = False


def _rl(seq):
    """Marca sequências invisíveis para o readline não errar a largura do prompt."""
    return f'\001{seq}\002'


def git_branch(path):
    """Lê .git/HEAD subindo os diretórios — sem rodar o git."""
    try:
        cur = path
        while True:
            dot_git = os.path.join(cur, '.git')
            if os.path.isdir(dot_git):
                head = os.path.join(dot_git, 'HEAD')
                break
            if os.path.isfile(dot_git):             # worktree/submódulo: "gitdir: caminho"
                with open(dot_git) as f:
                    content = f.read().strip()
                if content.startswith('gitdir:'):
                    head = os.path.join(cur, content[7:].strip(), 'HEAD')
                    break
            parent = os.path.dirname(cur)
            if parent == cur:
                return None
            cur = parent
        with open(head) as f:
            ref = f.read().strip()
    except OSError:
        return None
    if ref.startswith('ref: refs/heads/'):
        return ref[len('ref: refs/heads/'):]
    return ref[:7]


def short_path(path, home, limit=40):
    """~ no lugar do HOME e, se ficar longo, abrevia os diretórios do meio (estilo fish)."""
    if home and (path == home or path.startswith(home.rstrip('/') + '/')):
        path = '~' + path[len(home.rstrip('/')):]
    if len(path) <= limit:
        return path
    parts = path.split('/')
    short = [p[:2] if p.startswith('.') else p[:1] for p in parts[:-1]]
    return '/'.join(short + parts[-1:])


def _fmt_duration(seconds):
    if seconds < 60:
        return f'{seconds:.1f}s'
    return f'{int(seconds // 60)}m{int(seconds % 60):02d}s'


def header(sh):
    paint = colors.painter(1)
    try:
        cwd = sh.vars.get('PWD') or os.getcwd()
    except OSError:
        cwd = '?'
    who = f'{_USER}@{_HOST}' if _HOST else _USER
    parts = [paint(who, 'bold', 'green'),
             paint(short_path(cwd, sh.vars.get('HOME')), 'bold', 'blue')]
    branch = git_branch(cwd)
    if branch:
        parts.append(paint(f'⎇ {branch}', 'magenta'))
    njobs = len(sh.jobs)
    if njobs:
        parts.append(paint(f'⚙ {njobs} job' + ('s' if njobs > 1 else ''), 'yellow'))
    if sh.last_duration >= 2:
        parts.append(paint(f'⏱ {_fmt_duration(sh.last_duration)}', 'yellow'))
    if sh.last_status:
        parts.append(paint(f'✘ {sh.last_status}', 'red'))
    return ' '.join(parts) + '\n'


def ps1(sh):
    if not (_PROMPT_COLOR and colors.ENABLED and colors.isatty(1)):
        return 'msh❯ '
    color = '\033[1;32m' if sh.last_status == 0 else '\033[1;31m'
    return _rl(color) + 'msh❯' + _rl('\033[0m') + ' '


def ps2(sh):
    if not (_PROMPT_COLOR and colors.ENABLED and colors.isatty(1)):
        return '   … '
    return _rl('\033[90m') + '   …' + _rl('\033[0m') + ' '
