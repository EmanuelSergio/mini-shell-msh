"""
Controle de jobs.

Um *job* é um pipeline inteiro (ex.: `cat f | sort | uniq`): todos os processos dele
ficam no mesmo *grupo de processos* (PGID = PID do primeiro). O terminal só entrega
entrada/sinais de teclado (Ctrl+C, Ctrl+Z) ao grupo que está em primeiro plano
(tcsetpgrp), e é assim que o shell consegue parar, continuar e alternar jobs.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import List, Optional

from .syscalls import signame


def exit_code(status):
    """Status bruto do wait() -> código estilo shell ($?): 128+N se morreu pelo sinal N."""
    if status is None:
        return 0
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    if os.WIFSTOPPED(status):
        return 128 + os.WSTOPSIG(status)
    return 0


@dataclass
class Process:
    pid: int
    cmd: str
    status: Optional[int] = None      # status bruto do wait()
    completed: bool = False
    stopped: bool = False
    rusage: object = None             # recursos usados (vem do wait4)


class Job:
    def __init__(self, cmdline, background=False):
        self.id = 0                   # 0 = ainda não está na tabela
        self.cmdline = cmdline
        self.pgid: Optional[int] = None
        self.procs: List[Process] = []
        self.background = background
        self.notified = False
        self.tmodes = None            # modo do terminal salvo quando o job parou
        self.started = time.time()

    def find(self, pid):
        return next((p for p in self.procs if p.pid == pid), None)

    def is_completed(self):
        return all(p.completed for p in self.procs)

    def is_stopped(self):
        return (any(p.stopped for p in self.procs)
                and all(p.completed or p.stopped for p in self.procs))

    def exit_status(self, pipefail=False):
        if not self.procs:
            return 0
        if pipefail:                  # último status diferente de zero do pipeline
            for p in reversed(self.procs):
                code = exit_code(p.status)
                if code:
                    return code
            return 0
        return exit_code(self.procs[-1].status)

    def state(self):
        if self.is_stopped():
            return 'Parado'
        if self.is_completed():
            status = self.procs[-1].status
            if status is not None and os.WIFSIGNALED(status):
                return f'Morto ({signame(os.WTERMSIG(status))})'
            code = exit_code(status)
            return 'Concluído' if code == 0 else f'Saída {code}'
        return 'Rodando'


class JobTable:
    def __init__(self):
        self._jobs = {}
        self._order = []              # último = job atual (+), penúltimo = anterior (-)

    def __iter__(self):
        return iter(sorted(self._jobs.values(), key=lambda j: j.id))

    def __len__(self):
        return len(self._jobs)

    def add(self, job):
        job.id = max(self._jobs, default=0) + 1
        self._jobs[job.id] = job
        self.touch(job)

    def touch(self, job):
        if job.id in self._order:
            self._order.remove(job.id)
        self._order.append(job.id)

    def remove(self, job):
        self._jobs.pop(job.id, None)
        if job.id in self._order:
            self._order.remove(job.id)

    def find_pid(self, pid):
        for job in self._jobs.values():
            if job.find(pid):
                return job
        return None

    def current(self):
        return self._jobs[self._order[-1]] if self._order else None

    def previous(self):
        return self._jobs[self._order[-2]] if len(self._order) > 1 else None

    def marker(self, job):
        if job is self.current():
            return '+'
        if job is self.previous():
            return '-'
        return ' '

    def has_stopped(self):
        return any(j.is_stopped() for j in self._jobs.values())

    def get(self, spec):
        """Resolve %1, %%, %+, %-, %nome (ou só o número)."""
        if spec in (None, '', '%', '%%', '%+'):
            job = self.current()
        elif spec == '%-':
            job = self.previous()
        else:
            s = spec[1:] if spec.startswith('%') else spec
            if s.isdigit():
                job = self._jobs.get(int(s))
            else:
                found = [j for j in self._jobs.values() if j.cmdline.startswith(s)]
                if len(found) > 1:
                    raise KeyError(f'{spec}: job ambíguo')
                job = found[0] if found else None
        if job is None:
            raise KeyError(f'{spec or "%%"}: job inexistente')
        return job
