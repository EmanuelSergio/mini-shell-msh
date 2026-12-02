"""Controle de jobs: jobs, fg, bg, kill, wait."""
import os
import signal

from .. import colors
from .. import syscalls as sc
from ..errors import BuiltinError
from . import builtin

CAT = 'Processos e jobs'


def _job(sh, argv):
    try:
        return sh.jobs.get(argv[1] if len(argv) > 1 else None)
    except KeyError as e:
        raise BuiltinError(e.args[0]) from None


def _require_job_control(sh):
    if not sh.job_control:
        raise BuiltinError('sem controle de jobs (o shell não é interativo)')


@builtin('jobs', 'jobs [-l]', 'lista os jobs em segundo plano ou parados (-l: PIDs e PGID)', CAT)
def b_jobs(sh, argv):
    if not sh.in_child:
        sh.reap_jobs()
    long = '-l' in argv
    for job in list(sh.jobs):
        sh.out(sh.format_job(job, long) + '\n')
        if job.is_completed() and not sh.in_child:
            sh.jobs.remove(job)
    return 0


@builtin('fg', 'fg [%job]', 'traz o job para o primeiro plano (tcsetpgrp + SIGCONT)', CAT)
def b_fg(sh, argv):
    _require_job_control(sh)
    job = _job(sh, argv)
    sh.out(job.cmdline + '\n')
    job.background = False
    return sh.wait_foreground(job, cont=True)


@builtin('bg', 'bg [%job]', 'continua um job parado em segundo plano (SIGCONT)', CAT)
def b_bg(sh, argv):
    _require_job_control(sh)
    job = _job(sh, argv)
    if not job.is_stopped():
        raise BuiltinError(f'o job {job.id} já está rodando em segundo plano')
    for p in job.procs:
        p.stopped = False
    job.background = True
    job.notified = False
    sh.signal_job(job, signal.SIGCONT)
    sh.out(f'[{job.id}]{sh.jobs.marker(job)} {job.cmdline} &\n')
    return 0


def parse_signal(spec):
    spec = spec.upper()
    if spec.isdigit():
        return int(spec)
    name = spec if spec.startswith('SIG') else 'SIG' + spec
    sig = getattr(signal, name, None)
    if not isinstance(sig, signal.Signals):
        raise BuiltinError(f'{spec}: sinal inválido (veja kill -l)')
    return sig


def _list_signals(sh):
    paint = colors.painter(1)
    sigs = sorted({s for s in signal.Signals if not s.name.startswith('SIG_')}, key=int)
    cells = [f'{paint(f"{int(s):>2}", "bold")} {s.name[3:]:<8}' for s in sigs]
    for i in range(0, len(cells), 5):
        sh.out('  '.join(cells[i:i + 5]) + '\n')


@builtin('kill', 'kill [-SINAL | -s SINAL | -l] pid|%job...', 'envia um sinal (padrão SIGTERM) a processos ou jobs', CAT)
def b_kill(sh, argv):
    args = argv[1:]
    if not args:
        raise BuiltinError('uso: kill [-SINAL] pid|%job...', 2)
    if args[0] == '-l':
        _list_signals(sh)
        return 0
    sig = signal.SIGTERM
    if args[0] == '-s' and len(args) > 1:
        sig, args = parse_signal(args[1]), args[2:]
    elif args[0].startswith('-') and len(args[0]) > 1:
        sig, args = parse_signal(args[0][1:]), args[1:]
    status = 0
    for target in args:
        try:
            if target.startswith('%'):
                job = sh.jobs.get(target)
                sh.signal_job(job, sig)
                if job.is_stopped() and sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                    try:                                  # parado só trata o sinal ao continuar
                        sh.signal_job(job, signal.SIGCONT)
                    except OSError:                       # (o macOS dá EPERM se já morreu)
                        pass
            else:
                sc.kill(int(target), sig)
        except KeyError as e:
            sh.error(f'kill: {e.args[0]}')
            status = 1
        except ValueError:
            sh.error(f'kill: {target}: pid inválido')
            status = 1
        except OSError as e:
            sh.error(f'kill: ({target}): {e.strerror}')
            status = 1
    return status


@builtin('wait', 'wait [%job|pid...]', 'espera jobs em segundo plano terminarem', CAT)
def b_wait(sh, argv):
    targets = []
    for spec in argv[1:]:
        try:
            targets.append(sh.jobs.get(spec) if spec.startswith('%') else sh.jobs.find_pid(int(spec)))
        except (KeyError, ValueError):
            raise BuiltinError(f'{spec}: job ou pid inválido', 127) from None
    targets = [t for t in targets if t] or list(sh.jobs)
    status = 0
    for job in targets:
        while not job.is_completed() and not job.is_stopped():
            try:
                pid, st, ru = sc.wait4(-1, os.WUNTRACED)
            except ChildProcessError:
                break
            sh.update_process(pid, st, ru)
        status = job.exit_status(sh.options.pipefail)
        if job.is_completed():
            sh.jobs.remove(job)
    return status
