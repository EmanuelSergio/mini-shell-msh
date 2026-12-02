"""
Comandos criados pelo grupo: quemsou, zumbi, orfao e pipecap.

Cada um mostra na prática um conceito de processos ou de comunicação entre
processos. As chamadas importantes (fork, wait4, pipe, write, fcntl) passam pelo
módulo `syscalls`, então `trace on` mostra o que acontece por baixo.
"""
import fcntl
import os
import pwd
import time

from .. import colors
from .. import syscalls as sc
from ..errors import BuiltinError
from . import builtin
from .ostools import _STATES

CAT = 'Comandos do grupo'


# ============================================================ funções auxiliares

def _no_args(argv):
    if len(argv) > 1:
        raise BuiltinError('este comando não recebe argumentos', 2)


def _seconds(argv):
    """Lê o argumento opcional `segundos` (padrão 0)."""
    if len(argv) > 2:
        raise BuiltinError('argumentos demais', 2)
    if len(argv) == 1:
        return 0.0
    try:
        value = float(argv[1])
    except ValueError:
        raise BuiltinError(f'{argv[1]}: número de segundos inválido', 2) from None
    if not 0 <= value <= 3600:
        raise BuiltinError('use um valor entre 0 e 3600 segundos', 2)
    return value


def _ps(sh, pid):
    """Devolve (ppid, estado, nome) de um processo, perguntando ao `ps`; None se ele não existe."""
    ps = sh.find_command('ps', count=False)
    if not ps:
        raise BuiltinError('ps não encontrado no PATH')
    text, _ = sh.capture_argv([ps, '-o', 'pid=,ppid=,stat=,comm=', '-p', str(pid)])
    for line in text.splitlines():
        f = line.split(None, 3)
        if len(f) == 4 and f[0] == str(pid):
            return int(f[1]), f[2], os.path.basename(f[3].strip())
    return None


def _proc_name(sh, pid):
    """Nome do programa de um processo: lê /proc no Linux ou pergunta ao `ps` no macOS."""
    if pid == sh.pid:
        return 'msh'
    try:
        with open(f'/proc/{pid}/comm', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        pass
    try:
        info = _ps(sh, pid)
    except BuiltinError:
        info = None
    return info[2] if info else '?'


def _state(code):
    return _STATES.get(code[:1], code)


def _read_all(fd):
    chunks = []
    while True:
        data = os.read(fd, 4096)
        if not data:
            return b''.join(chunks).decode('utf-8', 'replace')
        chunks.append(data)


# ============================================================ quemsou

@builtin('quemsou', 'quemsou',
         'mostra PID, PPID, grupo, sessão, usuário e terminal deste processo (compare com `quemsou | cat`)',
         CAT)
def b_quemsou(sh, argv):
    _no_args(argv)
    paint = colors.painter(1)
    pid, ppid = os.getpid(), os.getppid()
    pgid, sid = os.getpgrp(), os.getsid(0)
    uid, gid = os.getuid(), os.getgid()
    try:
        user = pwd.getpwuid(uid).pw_name
    except KeyError:
        user = '?'

    if pid == sh.pid:
        who = 'este processo é o próprio shell'
    else:
        who = f'este processo é um FILHO criado por fork() (o shell é o {sh.pid})'
    rows = [
        ('PID', pid, who),
        ('PPID', ppid, f'o pai: {_proc_name(sh, ppid)}'),
        ('PGID', pgid, 'grupo de processos (Ctrl+C e Ctrl+Z vão para o grupo inteiro)'),
        ('SID', sid, 'sessão (o conjunto de grupos ligado a um terminal)'),
        ('UID', uid, f'usuário {user} (decide o que o processo pode abrir)'),
        ('GID', gid, 'grupo do usuário'),
    ]
    try:
        tty = os.ttyname(0)
    except OSError:
        tty = None
    if tty is None:
        rows.append(('TTY', '-', 'a entrada não é um terminal (pipe, arquivo ou script)'))
    else:
        try:
            fg = os.tcgetpgrp(0)
            owner = 'este grupo' if fg == pgid else f'o grupo {fg}'
            rows.append(('TTY', tty, f'terminal; quem está em primeiro plano é {owner}'))
        except OSError:
            rows.append(('TTY', tty, 'terminal'))

    for name, value, desc in rows:
        sh.out(f"{paint(f'{name:<5}', 'bold', 'cyan')} {str(value):<12} {paint(desc, 'gray')}\n")
    return 0


# ============================================================ zumbi

@builtin('zumbi', 'zumbi [segundos]',
         'cria um processo zumbi: o filho termina, mas o pai ainda não chamou wait() (tente `zumbi 20 &` e `ptree`)',
         CAT)
def b_zumbi(sh, argv):
    keep = _seconds(argv)
    paint = colors.painter(1)
    sh._flush()                                     # senão o filho herdaria texto ainda não escrito
    pid = sc.fork()
    if pid == 0:
        os._exit(7)                                 # o filho termina na hora, com código 7

    reaped = False
    try:
        sh.out(f'1. fork() = {pid}; o filho chamou _exit(7) e terminou\n')

        info, deadline = None, time.monotonic() + 3
        while time.monotonic() < deadline:          # espera o kernel marcar o filho como zumbi
            info = _ps(sh, pid)
            if info is None or info[1].startswith('Z'):
                break
            time.sleep(0.05)
        sh.out('2. o pai (este processo) ainda não chamou wait(); o kernel guarda o filho\n'
               '   na tabela de processos só para entregar o código de saída depois:\n')
        if info:
            ppid, st, _ = info
            sh.out('     ' + paint(f'pid={pid}  ppid={ppid}  estado={st} ({_state(st)})', 'bold', 'red') + '\n')
        else:
            sh.out('     (o ps não encontrou o processo)\n')

        if keep:
            sh.out(f'   deixando o zumbi vivo por {keep:g} s (veja com `ptree` ou `ps`)...\n')
            sh._flush()
            time.sleep(keep)

        _, status, _ = sc.wait4(pid, 0)
        reaped = True
        sh.out(f'3. wait4({pid}) = {sc.describe_status(status)}; o pai leu o código e o kernel liberou o filho\n')
        gone = _ps(sh, pid) is None
        sh.out(f'4. ps -p {pid}: ' + ('o processo não existe mais\n' if gone else 'ainda aparece (inesperado)\n'))
        sh.out(paint('Um zumbi não usa CPU nem a memória do programa, mas ocupa uma entrada na tabela de\n'
                     'processos. Se o pai nunca chamar wait(), os zumbis se acumulam.', 'gray') + '\n')
        return 0 if gone else 1
    finally:
        if not reaped:                              # erro ou Ctrl+C no meio: não deixa zumbi para trás
            try:
                sc.waitpid(pid, 0)
            except ChildProcessError:
                pass


# ============================================================ orfao

def _orfao_neto(report_w, sync_r, sync_w):
    """Neto: anota quem é o pai, libera o pai para morrer e espera ser adotado."""
    try:
        sc.close(sync_r)
        before = os.getppid()
        sc.write(sync_w, b'1')                      # "já anotei, pode terminar"
        sc.close(sync_w)
        after, deadline = before, time.monotonic() + 3
        while after == before and time.monotonic() < deadline:
            time.sleep(0.01)
            after = os.getppid()
        sc.write(report_w, f'{os.getpid()} {before} {after}\n'.encode())
    finally:
        os._exit(0)


def _orfao_filho(report_r, report_w, sync_r, sync_w):
    """Filho: cria o neto, espera ele anotar o PPID e termina, deixando-o órfão."""
    try:
        sc.close(report_r)
        if sc.fork() == 0:
            _orfao_neto(report_w, sync_r, sync_w)
        sc.close(report_w)
        sc.close(sync_w)
        os.read(sync_r, 1)
    finally:
        os._exit(0)


@builtin('orfao', 'orfao',
         'cria filho e neto; o filho termina e o neto órfão é adotado por outro processo',
         CAT, aliases=('órfão',))
def b_orfao(sh, argv):
    _no_args(argv)
    paint = colors.painter(1)
    report_r, report_w = sc.pipe()                  # neto -> shell: o que ele observou
    sync_r, sync_w = sc.pipe()                      # neto -> filho: "pode terminar"
    sh._flush()
    child = sc.fork()
    if child == 0:
        _orfao_filho(report_r, report_w, sync_r, sync_w)
    for fd in (report_w, sync_r, sync_w):
        sc.close(fd)
    try:
        _, status, _ = sc.wait4(child, 0)
        report = _read_all(report_r).split()        # só chega EOF quando o neto fecha a ponta dele
    finally:
        sc.close(report_r)
    if len(report) != 3:
        raise BuiltinError('o neto não respondeu')
    grandchild, before, after = map(int, report)

    sh.out(f'1. fork() = {child}: o filho\n')
    sh.out(f'2. o filho fez fork() = {grandchild}: o neto\n')
    sh.out(f'3. neto {grandchild}: meu pai é o {before}\n')
    sh.out(f'4. o filho {child} terminou e o shell o recolheu com wait4() ({sc.describe_status(status)})\n')
    if after == before:
        sh.out(f'5. neto {grandchild}: meu pai continua sendo o {before} (não fui adotado em 3 s)\n')
        return 1
    adopted = paint(f'agora meu pai é o {after} ({_proc_name(sh, after)})', 'bold', 'green')
    sh.out(f'5. neto {grandchild}: {adopted}, fui adotado\n')
    sh.out(paint('O neto ficou órfão. O kernel o entregou ao init (PID 1) ou ao "subreaper" mais\n'
                 'próximo, que vai chamar wait() quando ele terminar, para ele não virar zumbi para sempre.',
                 'gray') + '\n')
    return 0


# ============================================================ pipecap

@builtin('pipecap', 'pipecap', 'mede quantos bytes cabem no buffer de um pipe antes de o write() bloquear',
         CAT)
def b_pipecap(sh, argv):
    _no_args(argv)
    paint = colors.painter(1)
    r, w = sc.pipe()
    try:
        sc.set_nonblocking(w)                       # com O_NONBLOCK, pipe cheio = erro EAGAIN
        total, accepted, refused = 0, 0, 0
        chunk = 4096
        block = b'x' * chunk
        while chunk >= 1:                           # ninguém lê: enche até o kernel recusar
            try:
                total += sc.write(w, block[:chunk])
                accepted += 1
            except BlockingIOError:
                refused += 1
                chunk //= 2                         # tenta pedaços menores para achar o byte exato
        kernel = None
        get_size = getattr(fcntl, 'F_GETPIPE_SZ', None)     # só existe no Linux
        if get_size is not None:
            try:
                kernel = fcntl.fcntl(w, get_size)
            except OSError:
                pass
    finally:
        sc.close(r)
        sc.close(w)

    sh.out(f'pipe() = [{r}, {w}]; ninguém lê da ponta {r}, e a ponta {w} está com O_NONBLOCK\n')
    sh.out(f'{accepted} write() aceitos, {refused} recusados com EAGAIN (pipe cheio)\n')
    sh.out(paint(f'capacidade do pipe: {total} bytes ({total / 1024:g} KiB)', 'bold', 'green') + '\n')
    if kernel is not None:
        sh.out(f'o kernel confirma: fcntl(F_GETPIPE_SZ) = {kernel}\n')
    sh.out(paint('Num pipe normal (sem O_NONBLOCK), quem escreve dorme aqui até alguém ler.\n'
                 'É por isso que em `yes | sleep 5` o yes fica parado esperando o sleep.', 'gray') + '\n')
    return 0
