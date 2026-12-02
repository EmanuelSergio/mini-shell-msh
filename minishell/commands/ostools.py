"""Ferramentas didáticas de SO: trace, explain, ptree, lsfd, ulimit, umask."""
import fcntl
import os
import resource
import stat
import sys
from collections import defaultdict

from .. import colors
from .. import syscalls as sc
from ..errors import BuiltinError, ShellSyntaxError
from . import builtin

CAT = 'Sistema operacional'


# ============================================================ trace / explain

@builtin('trace', "trace [on|off|'comando']",
         'mostra ao vivo cada syscall (fork, execve, pipe, dup2, wait4...) feita pelo shell', CAT)
def b_trace(sh, argv):
    if len(argv) == 1:
        sc.enable(not sc.enabled())
    elif argv[1] in ('on', 'off'):
        sc.enable(argv[1] == 'on')
    else:                                           # trace 'ls | wc -l': só para este comando
        was = sc.enabled()
        sc.enable(True)
        try:
            return sh.run_source(' '.join(argv[1:]))
        finally:
            sc.enable(was)
    paint = colors.painter(2)
    state = paint('ligado', 'bold', 'green') if sc.enabled() else paint('desligado', 'bold', 'red')
    sh.err(f'trace de syscalls {state}\n')
    return 0


@builtin('explain', "explain 'comando'", 'mostra a AST do comando e as syscalls que ele vai gerar (sem executar)', CAT)
def b_explain(sh, argv):
    from ..explain import explain
    from ..parser import parse
    source = ' '.join(argv[1:])
    if not source.strip():
        raise BuiltinError("uso: explain 'cmd1 | cmd2 > arq'  (use aspas para o shell não executar o pipe)", 2)
    try:
        tree = parse(source, sh.aliases)
    except ShellSyntaxError as e:
        raise BuiltinError(str(e), 2) from None
    sh.out(explain(sh, tree))
    return 0


# ============================================================ ptree

_STATES = {'R': 'rodando', 'S': 'dormindo', 'T': 'parado', 'Z': 'zumbi', 'I': 'ocioso',
           'U': 'espera ininterrupta', 'D': 'espera ininterrupta (E/S)'}


@builtin('ptree', 'ptree [pid]', 'árvore de processos a partir do shell, com PGID e estado de cada um', CAT)
def b_ptree(sh, argv):
    root = sh.pid
    if len(argv) > 1:
        try:
            root = int(argv[1])
        except ValueError:
            raise BuiltinError(f'{argv[1]}: pid inválido') from None
    ps = sh.find_command('ps')
    if not ps:
        raise BuiltinError('ps não encontrado no PATH')
    text, code = sh.capture_argv([ps, '-A', '-o', 'pid=,ppid=,pgid=,stat=,comm='])
    procs, children = {}, defaultdict(list)
    for line in text.splitlines():
        f = line.split(None, 4)
        if len(f) < 5 or not f[0].isdigit():
            continue
        pid, ppid, pgid = int(f[0]), int(f[1]), int(f[2])
        procs[pid] = (ppid, pgid, f[3], os.path.basename(f[4].strip()))
        children[ppid].append(pid)
    if root not in procs:
        raise BuiltinError(f'processo {root} não encontrado')

    paint = colors.painter(1)
    try:
        fg_pgid = os.tcgetpgrp(0)
    except OSError:
        fg_pgid = None
    job_of = {}
    for job in sh.jobs:
        for p in job.procs:
            job_of[p.pid] = job

    chain, p = [], procs[root][0]
    while p in procs and len(chain) < 12:
        chain.append(p)
        if p in (0, 1):
            break
        p = procs[p][0]
    if chain:
        sh.out(paint('ancestrais: ', 'gray')
               + paint(' → ', 'gray').join(f'{procs[q][3]}({q})' for q in reversed(chain)) + '\n')

    def label(pid):
        ppid, pgid, st, comm = procs[pid]
        tags = []
        if pid == sh.pid:
            comm = 'msh'
            tags.append(paint('← este shell (interpretador Python)', 'cyan'))
        if pid in job_of:
            j = job_of[pid]
            tags.append(paint(f'← job [{j.id}]', 'yellow'))
        if fg_pgid is not None and pgid == fg_pgid:
            tags.append(paint('★ primeiro plano', 'green'))
        state = _STATES.get(st[0], st)
        color = {'T': 'yellow', 'Z': 'red', 'R': 'green'}.get(st[0], 'gray')
        return (paint(comm, 'bold') + ' ' + paint(f'pid={pid} pgid={pgid}', 'gray')
                + ' ' + paint(state, color) + (' ' + ' '.join(tags) if tags else ''))

    lines = [label(root)]

    def walk(pid, prefix):
        kids = sorted(children.get(pid, []))
        for k, kid in enumerate(kids):
            last = k == len(kids) - 1
            lines.append(prefix + ('└── ' if last else '├── ') + label(kid))
            walk(kid, prefix + ('    ' if last else '│   '))

    walk(root, '')
    sh.out('\n'.join(lines) + '\n')
    sh.out(paint('(o "ps" que aparece como filho é o próprio processo usado para coletar os dados)', 'gray') + '\n')
    return 0


# ============================================================ lsfd

_F_GETPATH = 50     # fcntl do macOS que devolve o caminho de um fd


def _fd_path(fd):
    if sys.platform == 'darwin':
        try:
            buf = fcntl.fcntl(fd, _F_GETPATH, bytes(1024))
            return buf.split(b'\0', 1)[0].decode('utf-8', 'replace')
        except OSError:
            return None
    try:
        return os.readlink(f'/proc/self/fd/{fd}')
    except OSError:
        return None


def _describe_fd(fd, st):
    mode = st.st_mode
    if stat.S_ISFIFO(mode):
        return 'pipe', f'pipe (inode {st.st_ino})' if st.st_ino else 'pipe'
    if stat.S_ISCHR(mode):
        try:
            if st.st_rdev == os.stat(os.devnull).st_rdev:
                return 'char', os.devnull
        except OSError:
            pass
        try:
            return 'tty', os.ttyname(fd)
        except OSError:
            return 'char', _fd_path(fd) or '?'
    if stat.S_ISSOCK(mode):
        return 'socket', 'socket'
    if stat.S_ISDIR(mode):
        return 'dir', _fd_path(fd) or '?'
    if stat.S_ISREG(mode):
        return 'arquivo', _fd_path(fd) or '?'
    return '?', _fd_path(fd) or '?'


@builtin('lsfd', 'lsfd', 'lista os descritores de arquivo abertos neste processo (teste: lsfd | cat, lsfd > x)', CAT)
def b_lsfd(sh, argv):
    paint = colors.painter(1)
    me = os.getpid()
    who = 'o próprio shell' if me == sh.pid else 'um processo filho (fork do shell)'
    rows = []
    limit = min(resource.getrlimit(resource.RLIMIT_NOFILE)[0], 1024)
    for fd in range(limit):
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        kind, target = _describe_fd(fd, st)
        try:
            flags = fcntl.fcntl(fd, fcntl.F_GETFL)
            acc = {os.O_RDONLY: 'r', os.O_WRONLY: 'w', os.O_RDWR: 'rw'}.get(flags & os.O_ACCMODE, '?')
            if flags & os.O_APPEND:
                acc += '+a'
            cloexec = fcntl.fcntl(fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
        except OSError:
            acc, cloexec = '?', 0
        notes = []
        if fd < 3:
            notes.append(('stdin', 'stdout', 'stderr')[fd])
        if cloexec:
            notes.append('cloexec: fecha no execve')
        if fd == sc.trace_fd():
            notes.append('cópia do stderr usada pelo trace')
        if target in ('/dev/urandom', '/dev/random'):
            notes.append('aberto pelo interpretador Python')
        rows.append((fd, acc, kind, target, ', '.join(notes)))
    sh.out(paint(f'descritores do processo {me} ({who})', 'bold') + '\n')
    sh.out(paint(f'{"FD":>3}  {"MODO":<5} {"TIPO":<8} {"DESTINO":<40} NOTAS', 'gray') + '\n')
    for fd, acc, kind, target, notes in rows:
        color = {'pipe': 'magenta', 'tty': 'green', 'arquivo': 'cyan'}.get(kind, 'reset')
        sh.out(f'{fd:>3}  {acc:<5} {paint(f"{kind:<8}", color)} {target:<40} {paint(notes, "gray")}\n')
    return 0


# ============================================================ limites e máscara

_LIMITS = [  # (opção, recurso, descrição, unidade, divisor)
    ('-c', 'RLIMIT_CORE', 'tamanho de core dump', 'KB', 1024),
    ('-d', 'RLIMIT_DATA', 'segmento de dados', 'KB', 1024),
    ('-f', 'RLIMIT_FSIZE', 'tamanho de arquivo', 'KB', 1024),
    ('-m', 'RLIMIT_RSS', 'memória residente', 'KB', 1024),
    ('-n', 'RLIMIT_NOFILE', 'arquivos abertos', '', 1),
    ('-s', 'RLIMIT_STACK', 'tamanho da pilha', 'KB', 1024),
    ('-t', 'RLIMIT_CPU', 'tempo de CPU', 's', 1),
    ('-u', 'RLIMIT_NPROC', 'processos do usuário', '', 1),
    ('-v', 'RLIMIT_AS', 'memória virtual', 'KB', 1024),
]


def _fmt_limit(value, div):
    return 'ilimitado' if value == resource.RLIM_INFINITY else str(value // div)


@builtin('ulimit', 'ulimit [-a] [-H] [-cdfmnstuv [valor]]',
         "mostra/altera limites de recursos (setrlimit). Ex.: (ulimit -t 1; py 'while 1: pass')", CAT)
def b_ulimit(sh, argv):
    available = [row for row in _LIMITS if hasattr(resource, row[1])]
    args = argv[1:]
    hard = '-H' in args
    args = [a for a in args if a not in ('-H', '-S')]
    if '-a' in args:
        for opt, name, desc, unit, div in available:
            soft, hard_v = resource.getrlimit(getattr(resource, name))
            value = hard_v if hard else soft
            unit_s = f'({unit})' if unit else ''
            sh.out(f'{desc + " " + unit_s:<32} {opt}  {_fmt_limit(value, div)}\n')
        return 0
    opt = '-f'
    if args and args[0].startswith('-'):
        opt = args.pop(0)
    row = next((r for r in available if r[0] == opt), None)
    if row is None:
        raise BuiltinError(f'{opt}: opção inválida')
    _, name, _, _, div = row
    res = getattr(resource, name)
    soft, hard_v = resource.getrlimit(res)
    if not args:
        sh.out(_fmt_limit(hard_v if hard else soft, div) + '\n')
        return 0
    value = args[0]
    new = resource.RLIM_INFINITY if value in ('unlimited', 'ilimitado') else int(value) * div
    try:
        if hard:
            resource.setrlimit(res, (min(soft, new) if new != resource.RLIM_INFINITY else soft, new))
        else:
            resource.setrlimit(res, (new, hard_v))
    except (ValueError, OSError) as e:
        raise BuiltinError(f'não foi possível alterar o limite: {e}') from None
    return 0


@builtin('umask', 'umask [-S] [modo]', 'mostra/altera a máscara de permissões de arquivos novos', CAT)
def b_umask(sh, argv):
    args = [a for a in argv[1:] if a != '-S']
    if args:
        try:
            os.umask(int(args[0], 8))
        except ValueError:
            raise BuiltinError(f'{args[0]}: modo octal inválido') from None
        return 0
    mask = os.umask(0)
    os.umask(mask)
    if '-S' in argv:
        perms = []
        for who, shift in (('u', 6), ('g', 3), ('o', 0)):
            allowed = ~mask >> shift & 7
            perms.append(who + '=' + ''.join(c for c, bit in (('r', 4), ('w', 2), ('x', 1)) if allowed & bit))
        sh.out(','.join(perms) + '\n')
    else:
        sh.out(f'{mask:04o}\n')
    return 0
