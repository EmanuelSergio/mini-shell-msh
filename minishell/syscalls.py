"""
Camada fina sobre as chamadas de sistema POSIX.

O módulo `os` do Python é um wrapper direto da libc: os.fork() chama fork(2),
os.execve() chama execve(2), os.pipe() chama pipe(2) e assim por diante. O shell
NÃO usa subprocess nem os.system — toda criação de processo, pipe, redirecionamento
e controle de terminal passa por este módulo.

Centralizar as chamadas aqui permite o comando `trace on`, que imprime cada syscall
feita pelo shell (e pelos filhos antes do execve), com argumentos e retorno, no
estilo do strace. É uma forma de "ver" o sistema operacional trabalhando.
"""
import errno
import fcntl
import json
import os
import signal

_enabled = False
_fd = None          # cópia do stderr original, com FD_CLOEXEC (some no execve)
_main_pid = os.getpid()
_color = False
_PALETTE = ('36', '35', '33', '32', '34', '96', '95', '93', '92', '94')


def setup():
    """Guarda uma cópia do stderr só para o trace.

    Assim, mesmo quando um filho redireciona o próprio stderr (2>arquivo), as
    linhas do trace continuam indo para o terminal.
    """
    global _fd, _main_pid, _color
    try:
        _fd = fcntl.fcntl(2, fcntl.F_DUPFD_CLOEXEC, 10)
    except OSError:
        _fd = None
    _main_pid = os.getpid()
    _color = _fd is not None and os.isatty(_fd) and 'NO_COLOR' not in os.environ


def enable(flag=True):
    global _enabled
    _enabled = bool(flag)


def enabled():
    return _enabled


def trace_fd():
    return _fd


# ------------------------------------------------------------------ formatação

def _q(s):
    return json.dumps(s, ensure_ascii=False)


def signame(sig):
    try:
        return signal.Signals(sig).name
    except ValueError:
        return f'SIG{sig}'


def describe_status(status):
    """Traduz o status bruto devolvido por wait() para texto."""
    if os.WIFEXITED(status):
        return f'saiu com código {os.WEXITSTATUS(status)}'
    if os.WIFSIGNALED(status):
        core = ', core dump' if os.WCOREDUMP(status) else ''
        return f'morto por {signame(os.WTERMSIG(status))}{core}'
    if os.WIFSTOPPED(status):
        return f'parado por {signame(os.WSTOPSIG(status))}'
    if os.WIFCONTINUED(status):
        return 'continuou (SIGCONT)'
    return f'status {status}'


_OFLAGS = (('O_WRONLY', os.O_WRONLY), ('O_RDWR', os.O_RDWR), ('O_CREAT', os.O_CREAT),
           ('O_TRUNC', os.O_TRUNC), ('O_APPEND', os.O_APPEND))


def _oflags(flags):
    names = [name for name, bit in _OFLAGS if flags & bit]
    if not flags & (os.O_WRONLY | os.O_RDWR):
        names.insert(0, 'O_RDONLY')
    return '|'.join(names)


def _wflags(options):
    names = [n for n in ('WNOHANG', 'WUNTRACED', 'WCONTINUED') if options & getattr(os, n)]
    return '|'.join(names) or '0'


def _show_wait(result):
    pid, status = result[0], result[1]
    if pid == 0:
        return '0  (nenhum filho mudou de estado)'
    return f'{pid}  ({describe_status(status)})'


def _emit(call, result):
    if not _enabled or _fd is None:
        return
    pid = os.getpid()
    who = 'shell' if pid == _main_pid else 'filho'
    tag = f'[{who} {pid}]'
    if _color:
        color = '1;37' if who == 'shell' else _PALETTE[pid % len(_PALETTE)]
        line = f'\033[{color}m{tag}\033[0m \033[1m{call}\033[0m \033[90m=\033[0m {result}\n'
    else:
        line = f'{tag} {call} = {result}\n'
    try:
        os.write(_fd, line.encode('utf-8', 'replace'))
    except OSError:
        pass


def _fail(call, exc):
    name = errno.errorcode.get(exc.errno, '?')
    _emit(call, f'-1 {name} ({exc.strerror})')


def _run(describe, fn, *args, show=str):
    """Executa fn(*args); se o trace estiver ligado, registra a chamada e o retorno."""
    if not _enabled:
        return fn(*args)
    try:
        result = fn(*args)
    except OSError as exc:
        _fail(describe(), exc)
        raise
    _emit(describe(), show(result))
    return result


def _zero(_):
    return '0'


# ------------------------------------------------------------------ processos

def fork():
    """fork(2): duplica o processo. Devolve 0 no filho e o PID do filho no pai."""
    pid = os.fork()
    if pid:
        _emit('fork()', f'{pid}  (novo processo filho)')
    return pid


def execve(path, argv, env):
    """execve(2): substitui a imagem do processo atual pelo programa `path`."""
    call = f'execve({_q(path)}, [{", ".join(_q(a) for a in argv)}], envp[{len(env)}])'
    _emit(call, '…  (não retorna: o processo vira o novo programa)')
    try:
        os.execve(path, argv, env)
    except OSError as exc:
        _fail(call, exc)
        raise


def wait4(pid, options):
    """wait4(2): espera um filho mudar de estado e devolve (pid, status, rusage)."""
    return _run(lambda: f'wait4({pid}, {_wflags(options)})', os.wait4, pid, options, show=_show_wait)


def waitpid(pid, options):
    return _run(lambda: f'waitpid({pid}, {_wflags(options)})', os.waitpid, pid, options, show=_show_wait)


def kill(pid, sig):
    return _run(lambda: f'kill({pid}, {signame(sig)})', os.kill, pid, sig, show=_zero)


def setpgid(pid, pgid):
    return _run(lambda: f'setpgid({pid}, {pgid})', os.setpgid, pid, pgid, show=_zero)


def tcsetpgrp(fd, pgid):
    return _run(lambda: f'tcsetpgrp({fd}, {pgid})', os.tcsetpgrp, fd, pgid, show=_zero)


# ------------------------------------------------------------------ descritores

def pipe():
    """pipe(2): cria um canal (leitura, escrita) no kernel."""
    return _run(lambda: 'pipe()', os.pipe, show=lambda r: f'[{r[0]}, {r[1]}]  (leitura={r[0]}, escrita={r[1]})')


def dup2(fd, fd2):
    return _run(lambda: f'dup2({fd}, {fd2})', os.dup2, fd, fd2, show=lambda r: str(fd2))


def dup_high(fd):
    """Duplica `fd` para um número >= 10, com FD_CLOEXEC (usado para salvar fds)."""
    return _run(lambda: f'fcntl({fd}, F_DUPFD_CLOEXEC, 10)', fcntl.fcntl, fd, fcntl.F_DUPFD_CLOEXEC, 10)


def close(fd):
    return _run(lambda: f'close({fd})', os.close, fd, show=_zero)


def open(path, flags, mode=0o666):  # noqa: A001 - espelha o nome da syscall
    def describe():
        extra = f', 0{mode:o}' if flags & os.O_CREAT else ''
        return f'open({_q(path)}, {_oflags(flags)}{extra})'
    return _run(describe, os.open, path, flags, mode)


def write(fd, data):
    """write(2): escreve bytes num descritor e devolve quantos o kernel aceitou."""
    return _run(lambda: f'write({fd}, <{len(data)} bytes>)', os.write, fd, data)


def set_nonblocking(fd):
    """fcntl(F_SETFL, O_NONBLOCK): read/write passam a falhar com EAGAIN em vez de esperar."""
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    return _run(lambda: f'fcntl({fd}, F_SETFL, O_NONBLOCK)', fcntl.fcntl, fd, fcntl.F_SETFL,
                flags | os.O_NONBLOCK, show=_zero)


def lseek(fd, pos, how):
    return _run(lambda: f'lseek({fd}, {pos}, SEEK_SET)', os.lseek, fd, pos, how)


def unlink(path):
    return _run(lambda: f'unlink({_q(path)})', os.unlink, path, show=_zero)


def chdir(path):
    return _run(lambda: f'chdir({_q(path)})', os.chdir, path, show=_zero)
