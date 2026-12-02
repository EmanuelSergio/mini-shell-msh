"""
Núcleo do shell: estado (variáveis, jobs, opções) e o executor da AST.

É aqui que ficam as partes de sistema operacional do trabalho:

  * fork() + execve()      criam processos e carregam programas;
  * pipe() + dup2()        ligam a saída de um comando à entrada do próximo;
  * open() + dup2()        implementam os redirecionamentos;
  * setpgid() + tcsetpgrp() colocam cada pipeline num grupo de processos e
                           decidem quem é dono do terminal (controle de jobs);
  * wait4()                colhe os filhos e mede os recursos que usaram;
  * kill()                 envia sinais (fg, bg, kill, Ctrl+Z).

Nada disso usa subprocess ou os.system: tudo passa por minishell.syscalls.
"""
from __future__ import annotations

import difflib
import errno
import os
import random
import resource
import shlex
import signal
import sys
import tempfile
import termios
import time
import traceback

from . import __version__, colors
from . import syscalls as sc
from .commands import BUILTINS
from .errors import (BuiltinError, ExpansionError, IncompleteInput, RedirectError,
                     ShellError, ShellExit, ShellSyntaxError)
from .expand import Expander
from .history import History
from .jobs import Job, JobTable, Process, exit_code
from .nodes import CommandList, ListItem, Pipeline, SimpleCommand, Subshell
from .parser import parse

KEYWORDS = ('time', '!')

# Sinais que o shell interativo ignora (para não ser parado/morto pelo teclado).
_SHELL_IGNORES = (signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU)

# Sinais que os filhos devolvem ao comportamento padrão. Detalhe importante: o
# Python ignora SIGPIPE e SIGXFSZ, e sinais *ignorados* sobrevivem ao execve. Sem
# este reset, em `yes | head` o `yes` receberia EPIPE em vez de morrer com SIGPIPE.
_CHILD_RESET = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN,
                signal.SIGTTOU, signal.SIGCHLD, signal.SIGPIPE, signal.SIGXFSZ)

_INPUT_OPS = ('<', '<<', '<<<', '<&')
_OPEN_FLAGS = {
    '<': os.O_RDONLY,
    '>': os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    '>|': os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    '>>': os.O_WRONLY | os.O_CREAT | os.O_APPEND,
    '&>': os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    '&>>': os.O_WRONLY | os.O_CREAT | os.O_APPEND,
}


class Options:
    def __init__(self):
        self.xtrace = False     # set -x : mostra cada comando antes de executar
        self.errexit = False    # set -e : sai no primeiro erro
        self.pipefail = False   # set -o pipefail


class Shell:
    def __init__(self, interactive=False, script_name='msh', args=None, history=None):
        self.vars = dict(os.environ)
        self.exported = set(os.environ)
        self.aliases = {}
        self.positional = list(args or [])
        self.script_name = script_name
        self.pid = os.getpid()
        self.start_time = time.monotonic()
        self.last_status = 0
        self.last_bg_pid = None
        self.last_duration = 0.0
        self.interactive = interactive
        self.job_control = False
        self.shell_pgid = os.getpgrp()
        self.shell_tmodes = None
        self.jobs = JobTable()
        self.fg_job = None
        self.in_child = False
        self.warned_stopped = False
        self.options = Options()
        self.expander = Expander(self)
        self.history = history if history is not None else History(None)
        self.path_cache = {}                # nome -> [caminho, acertos]  (comando `hash`)
        self._exe_key = None
        self._exe_names = set()
        self._cmdsub_status = None
        self._errexit_ok = True

        self.set_var('PWD', self._initial_pwd(), export=True)
        self.set_var('SHLVL', str(int(self.vars.get('SHLVL', '0') or 0) + 1), export=True)
        self.set_var('MSH_VERSION', __version__)

    @staticmethod
    def _initial_pwd():
        cwd = os.getcwd()
        env = os.environ.get('PWD')
        try:
            if env and os.path.samefile(env, cwd):
                return env
        except OSError:
            pass
        return cwd

    # ============================================================ saída

    def out(self, text, fd=1):
        """Escreve direto no descritor com write(2) — funciona igual antes/depois de dup2."""
        data = text.encode('utf-8', 'replace') if isinstance(text, str) else text
        while data:
            n = os.write(fd, data)
            data = data[n:]

    def err(self, text):
        try:
            self.out(text, 2)
        except OSError:
            pass

    def error(self, msg):
        paint = colors.painter(2)
        self.err(paint('msh: ', 'bold', 'red') + f'{msg}\n')

    def paint(self, text, *styles, fd=1):
        return colors.painter(fd)(text, *styles)

    @staticmethod
    def _flush():
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass

    # ============================================================ variáveis

    def get_param(self, name):
        if name == '?':
            return str(self.last_status)
        if name == '$':
            return str(self.pid)
        if name == '!':
            return str(self.last_bg_pid) if self.last_bg_pid else ''
        if name == '#':
            return str(len(self.positional))
        if name in ('@', '*'):
            return ' '.join(self.positional)
        if name == '0':
            return self.script_name
        if name.isdigit():
            k = int(name)
            return self.positional[k - 1] if 0 < k <= len(self.positional) else None
        if name == 'RANDOM':
            return str(random.randint(0, 32767))
        if name == 'SECONDS':
            return str(int(time.monotonic() - self.start_time))
        if name == 'PPID':
            return str(os.getppid())
        return self.vars.get(name)

    def set_var(self, name, value, export=False):
        self.vars[name] = value
        if export:
            self.exported.add(name)
        if name == 'PATH':
            self.path_cache.clear()

    def unset_var(self, name):
        self.vars.pop(name, None)
        self.exported.discard(name)

    def child_env(self, extra=None):
        """Ambiente passado ao execve: só as variáveis exportadas (+ VAR=x cmd)."""
        env = {k: self.vars[k] for k in self.exported if k in self.vars}
        env.update(extra or {})
        return env

    # ============================================================ controle de jobs

    def init_job_control(self):
        """Prepara o shell interativo para controlar jobs (como no manual da glibc)."""
        if not colors.isatty(0):
            return
        try:
            pgid = os.getpgrp()
            while os.tcgetpgrp(0) != pgid:          # espera até estar em primeiro plano
                os.kill(-pgid, signal.SIGTTIN)
                pgid = os.getpgrp()
            for sig in _SHELL_IGNORES:
                signal.signal(sig, signal.SIG_IGN)
            try:
                os.setpgid(0, 0)                    # o shell vira líder do próprio grupo
            except OSError:
                pass
            self.shell_pgid = os.getpgrp()
            os.tcsetpgrp(0, self.shell_pgid)        # ...e dono do terminal
            self.shell_tmodes = termios.tcgetattr(0)
            self.job_control = True
        except (OSError, termios.error) as e:
            self.error(f'controle de jobs desativado: {e}')

    def _give_terminal(self, pgid):
        try:
            sc.tcsetpgrp(0, pgid)
        except OSError:
            pass

    @staticmethod
    def _get_tmodes():
        try:
            return termios.tcgetattr(0)
        except termios.error:
            return None

    @staticmethod
    def _set_tmodes(modes):
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, modes)
        except termios.error:
            pass

    def signal_job(self, job, sig):
        if self.job_control and job.pgid:
            sc.kill(-job.pgid, sig)                 # PID negativo = o grupo inteiro
            return
        for p in job.procs:
            if not p.completed:
                try:
                    sc.kill(p.pid, sig)
                except ProcessLookupError:
                    pass

    def update_process(self, pid, status, rusage):
        """Registra no job certo o que o wait4() informou sobre `pid`."""
        job = self.fg_job if self.fg_job and self.fg_job.find(pid) else self.jobs.find_pid(pid)
        if job is None:
            return
        proc = job.find(pid)
        if os.WIFSTOPPED(status):
            proc.stopped = True
            job.notified = False
        elif os.WIFCONTINUED(status):
            proc.stopped = False
        else:
            proc.completed, proc.stopped = True, False
            proc.status, proc.rusage = status, rusage

    def reap_jobs(self):
        """Colhe, sem bloquear (WNOHANG), filhos em segundo plano que mudaram de estado."""
        while True:
            try:
                pid, status, rusage = sc.wait4(-1, os.WNOHANG | os.WUNTRACED | os.WCONTINUED)
            except ChildProcessError:
                return
            if pid == 0:
                return
            self.update_process(pid, status, rusage)

    def notify_jobs(self):
        """Avisa (antes do prompt) jobs que terminaram ou pararam."""
        if not len(self.jobs):
            return
        self.reap_jobs()
        for job in list(self.jobs):
            if job.is_completed():
                if self.interactive:
                    self.err(self.format_job(job, fd=2) + '\n')
                self.jobs.remove(job)
            elif job.is_stopped() and not job.notified:
                job.notified = True
                if self.interactive:
                    self.err(self.format_job(job, fd=2) + '\n')

    def format_job(self, job, long=False, fd=1):
        paint = colors.painter(fd)
        state = job.state()
        color = {'Rodando': 'green', 'Parado': 'yellow', 'Concluído': 'gray'}.get(state, 'red')
        running_bg = job.background and not job.is_stopped() and not job.is_completed()
        cmd = job.cmdline + (' &' if running_bg else '')
        head = f'[{job.id}]{self.jobs.marker(job)}  '
        if not long:
            return head + paint(f'{state:<14}', color) + ' ' + cmd
        lines = []
        for k, p in enumerate(job.procs):
            prefix = head if k == 0 else ' ' * len(head)
            pstate = 'Parado' if p.stopped else ('Concluído' if p.completed else 'Rodando')
            lines.append(prefix + paint(f'{p.pid:>7}', 'bold') + '  ' + paint(f'{pstate:<10}', color)
                         + ('  ' if k == 0 else '| ') + p.cmd)
        return '\n'.join(lines) + paint(f'   (pgid {job.pgid})', 'gray')

    # ============================================================ execução

    def run_source(self, source):
        """Executa um texto (script, -c, ~/.mshrc) comando a comando, como o bash."""
        return self.run_lines(source.splitlines(keepends=True))

    def run_lines(self, lines):
        buf = ''
        for line in lines:
            if line.endswith('\r\n'):             # script salvo no Windows (CRLF)
                line = line[:-2] + '\n'
            buf += line
            try:
                tree = parse(buf, self.aliases)
            except IncompleteInput:
                continue
            except ShellSyntaxError as e:
                self.error(e)
                self.last_status = 2
                return 2
            buf = ''
            self.run_list(tree)
            if not self.interactive:
                self.notify_jobs()                  # colhe jobs & que já terminaram
        if buf.strip():
            self.error('erro de sintaxe: fim inesperado da entrada')
            self.last_status = 2
        return self.last_status

    def run_list(self, lst: CommandList):
        status = self.last_status
        for item in lst.items:
            if item.background:
                status = self.launch_background(item.node)
            else:
                status = self.run_and_or(item.node)
            self.last_status = status
            if (self.options.errexit and status != 0 and not item.background
                    and self._errexit_ok and not self.interactive):
                raise ShellExit(status)
        return status

    def run_and_or(self, node):
        status = self.run_pipeline(node.first)
        last_ran = 0
        for k, (op, pipe) in enumerate(node.rest, 1):
            self.last_status = status
            if (op == '&&') == (status == 0):
                status = self.run_pipeline(pipe)
                last_ran = k
        final = node.rest[-1][1] if node.rest else node.first
        self._errexit_ok = last_ran == len(node.rest) and not final.negate
        return status

    def run_pipeline(self, pipe: Pipeline):
        t0 = time.perf_counter()
        ru0 = resource.getrusage(resource.RUSAGE_SELF) if pipe.timed else None
        status, job = self._execute_pipeline(pipe, background=False)
        if pipe.timed:
            self.report_time(time.perf_counter() - t0, job, ru0)
        if pipe.negate:
            status = 0 if status else 1
        return status

    def launch_background(self, node):
        """cmd & — cria o job e volta imediatamente para o prompt."""
        if node.rest:       # a && b &  -> um subshell (fork sem exec) roda a lista toda
            body = CommandList([ListItem(node, False)])
            pipe = Pipeline([Subshell(body, [], node.text)], text=node.text)
        else:
            pipe = node.first
        self._execute_pipeline(pipe, background=True)
        return 0

    def _execute_pipeline(self, pipe, background):
        cmds = pipe.commands
        # Caminho rápido: um único comando simples em primeiro plano. Se for builtin
        # (cd, export, exit...) ele PRECISA rodar no próprio processo do shell — num
        # filho, o `cd` mudaria o diretório do filho e não o do shell.
        if len(cmds) == 1 and not background and isinstance(cmds[0], SimpleCommand):
            cmd = cmds[0]
            self._cmdsub_status = None
            try:
                argv = self.expander.expand_argv(cmd.words)
            except ShellError as e:
                self.error(e)
                return 1, None
            if not argv:
                return self.run_assignments(cmd), None
            if argv[0] in BUILTINS:
                return self.run_builtin_here(argv, cmd), None
            if (self.interactive and len(argv) == 1 and not cmd.redirects
                    and os.path.isdir(argv[0])
                    and ('/' in argv[0] or not self.find_command(argv[0], count=False))):
                return self.run_builtin_here(['cd', argv[0]], cmd), None     # auto-cd
            return self.launch_job(pipe, background=False, first_argv=argv)
        return self.launch_job(pipe, background)

    def run_assignments(self, cmd):
        """VAR=valor sem comando: altera variáveis do próprio shell."""
        try:
            for a in cmd.assigns:
                value = self.expander.expand_string(a.value)
                if self.options.xtrace:
                    self.err(self.paint('+ ', 'gray', fd=2) + f'{a.name}={shlex.quote(value)}\n')
                self.set_var(a.name, value)
            if cmd.redirects:                       # ex.: `> arquivo` cria/trunca o arquivo
                saved = {}
                try:
                    self.apply_redirects(cmd.redirects, saved)
                finally:
                    self.restore_fds(saved)
        except ShellError as e:
            self.error(e)
            return 1
        return self._cmdsub_status or 0

    def run_builtin_here(self, argv, cmd):
        """Roda um builtin dentro do shell, com redirecionamentos temporários."""
        if argv == ['exec']:                        # `exec >log`: redireciona o próprio shell
            try:
                self.apply_redirects(cmd.redirects)
                return 0
            except (ShellError, OSError) as e:
                self.error(e)
                return 1
        saved_fds, saved_vars = {}, {}
        try:
            for a in cmd.assigns:                   # VAR=x builtin: vale só durante o comando
                saved_vars[a.name] = self.vars.get(a.name)
                self.vars[a.name] = self.expander.expand_string(a.value)
            self.apply_redirects(cmd.redirects, saved_fds)
            self.trace_cmd(argv)
            return self.call_builtin(argv)
        except ShellError as e:
            self.error(e)
            return 1
        finally:
            self._flush()
            self.restore_fds(saved_fds)
            for name, old in saved_vars.items():
                if old is None:
                    self.vars.pop(name, None)
                else:
                    self.vars[name] = old

    def call_builtin(self, argv):
        fn = BUILTINS[argv[0]]
        try:
            status = fn(self, argv)
            return 0 if status is None else status
        except BuiltinError as e:
            self.error(f'{argv[0]}: {e}')
            return e.code
        except BrokenPipeError:
            return 141
        except ShellError as e:
            self.error(f'{argv[0]}: {e}')
            return 1
        except OSError as e:
            self.error(f'{argv[0]}: {e.strerror or e}')
            return 1

    # ------------------------------------------------------------ pipelines

    def launch_job(self, pipe, background, first_argv=None):
        """Cria um processo por comando do pipeline, ligados por pipes.

        Para N comandos: N-1 pipe(), N fork(). No filho i:
            stdin  <- ponta de leitura do pipe anterior   (dup2(r, 0))
            stdout -> ponta de escrita do próximo pipe    (dup2(w, 1))
        O pai fecha as suas cópias das pontas; senão quem lê nunca veria EOF.
        """
        job = Job(pipe.text or ' | '.join(c.text for c in pipe.commands), background)
        n = len(pipe.commands)
        prev_r = None
        self._flush()
        for i, cmd in enumerate(pipe.commands):
            self._prehash(cmd)
            r = w = None
            if i < n - 1:
                r, w = sc.pipe()
            try:
                pid = sc.fork()
            except OSError as e:
                self.error(f'fork: {e.strerror}')
                for fd in (prev_r, r, w):
                    if fd is not None:
                        sc.close(fd)
                break
            if pid == 0:
                self._child_stage(cmd, job.pgid, background, prev_r, r, w,
                                  first_argv if i == 0 else None)
            # ---- pai ----
            if job.pgid is None:
                job.pgid = pid                      # o primeiro processo lidera o grupo
            if self.job_control:
                try:
                    sc.setpgid(pid, job.pgid)       # também no pai: evita corrida com o filho
                except OSError:
                    pass
            job.procs.append(Process(pid, cmd.text))
            if prev_r is not None:
                sc.close(prev_r)
            if w is not None:
                sc.close(w)
            prev_r = r

        if not job.procs:
            return 1, None
        if background:
            self.jobs.add(job)
            self.last_bg_pid = job.procs[-1].pid
            if self.interactive:
                self.err(f'[{job.id}] {job.procs[-1].pid}\n')
            return 0, job
        return self.wait_foreground(job), job

    def _child_stage(self, cmd, pgid, background, prev_r, r, w, argv):
        """Código que roda no FILHO logo após o fork(). Nunca retorna."""
        status = 1
        try:
            had_job_control = self.job_control
            self._become_child(pgid, foreground=not background)
            if prev_r is not None:
                sc.dup2(prev_r, 0)
                sc.close(prev_r)
            if w is not None:
                sc.close(r)
                sc.dup2(w, 1)
                sc.close(w)
            if background and not had_job_control and prev_r is None:
                fd = sc.open(os.devnull, os.O_RDONLY)   # sem controle de jobs, & lê de /dev/null
                sc.dup2(fd, 0)
                sc.close(fd)
            status = self._exec_command(cmd, argv)
        except ShellExit as e:
            status = e.code
        except ShellError as e:
            self.error(e)
            status = 1
        except KeyboardInterrupt:
            status = 130
        except BaseException:                       # noqa: BLE001 - o filho nunca pode voltar ao REPL
            traceback.print_exc()
            status = 1
        finally:
            self._exit_child(status)

    def _become_child(self, pgid, foreground):
        if self.job_control:
            me = os.getpid()
            try:
                sc.setpgid(0, pgid or me)
            except OSError:
                pass
            if foreground:
                self._give_terminal(pgid or me)      # SIGTTOU ainda está ignorado aqui
        self._enter_subshell()

    def _enter_subshell(self):
        """Estado de um processo filho que ainda roda código do shell."""
        for sig in _CHILD_RESET:
            signal.signal(sig, signal.SIG_DFL)
        self.in_child = True
        self.interactive = False
        self.job_control = False
        self.fg_job = None

    def _exit_child(self, status):
        self._flush()
        os._exit(status & 0xFF)

    def _exec_command(self, cmd, argv=None):
        if isinstance(cmd, Subshell):
            self.apply_redirects(cmd.redirects)
            return self.run_list(cmd.body)
        if argv is None:
            argv = self.expander.expand_argv(cmd.words)
        env = {a.name: self.expander.expand_string(a.value) for a in cmd.assigns}
        self.apply_redirects(cmd.redirects)
        if not argv:
            return 0
        self.trace_cmd(argv)
        if argv[0] in BUILTINS:                     # builtin dentro de pipeline: fork sem exec
            for k, v in env.items():
                self.set_var(k, v)
            return self.call_builtin(argv)
        self.exec_external(argv, env)
        return 127

    def exec_external(self, argv, env_extra):
        """Procura o programa no PATH e chama execve(). Só retorna (via exceção) em caso de erro."""
        name = argv[0]
        path = self.find_command(name)
        if path is None:
            if '/' in name:
                self.error(f'{name}: arquivo ou diretório inexistente')
            else:
                self.error(f'{name}: comando não encontrado{self._suggestion(name)}')
            raise ShellExit(127)
        env = self.child_env(env_extra)
        try:
            sc.execve(path, argv, env)
        except OSError as e:
            if e.errno == errno.ENOEXEC:             # script sem #!: roda com /bin/sh
                try:
                    sc.execve('/bin/sh', ['sh', path] + argv[1:], env)
                except OSError as e2:
                    e = e2
            if os.path.isdir(path):
                self.error(f'{name}: é um diretório')
            else:
                self.error(f'{name}: {e.strerror}')
            raise ShellExit(126 if e.errno in (errno.EACCES, errno.ENOEXEC, errno.EISDIR) else 127) from None

    def wait_foreground(self, job, cont=False):
        """Entrega o terminal ao job e espera até ele terminar ou parar (Ctrl+Z)."""
        self.fg_job = job
        if self.job_control:
            self._give_terminal(job.pgid)
            if cont and job.tmodes is not None:
                self._set_tmodes(job.tmodes)
        if cont:
            for p in job.procs:
                p.stopped = False
            job.notified = False
            self.signal_job(job, signal.SIGCONT)
        interrupted = False
        try:
            while not job.is_completed() and not job.is_stopped():
                try:
                    pid, status, rusage = sc.wait4(-1, os.WUNTRACED)
                except ChildProcessError:
                    for p in job.procs:
                        p.completed = True
                    break
                except KeyboardInterrupt:           # só acontece sem controle de jobs
                    interrupted = True
                    continue
                self.update_process(pid, status, rusage)
        finally:
            self.fg_job = None
            if self.job_control:
                if job.is_stopped():
                    job.tmodes = self._get_tmodes()
                self._give_terminal(self.shell_pgid)    # o shell pega o terminal de volta
                if self.shell_tmodes is not None:
                    self._set_tmodes(self.shell_tmodes)

        if job.is_stopped():
            if not job.id:
                self.jobs.add(job)
            self.jobs.touch(job)
            job.notified = True
            job.background = False
            self.err('\n' + self.format_job(job, fd=2) + '\n')
            return 128 + signal.SIGTSTP

        if job.id:
            self.jobs.remove(job)
        self.vars['PIPESTATUS'] = ' '.join(str(exit_code(p.status)) for p in job.procs)
        self.report_signals(job)
        last = job.procs[-1].status
        if interrupted and last is not None and os.WIFSIGNALED(last) and os.WTERMSIG(last) == signal.SIGINT:
            raise KeyboardInterrupt
        return job.exit_status(self.options.pipefail)

    def report_signals(self, job):
        """Mensagens como 'Segmentation fault: 11' quando um filho morre por sinal."""
        shown = set()
        for p in job.procs:
            if p.status is None or not os.WIFSIGNALED(p.status):
                continue
            sig = os.WTERMSIG(p.status)
            if sig == signal.SIGINT:
                if self.interactive and 'INT' not in shown:
                    self.err('\n')
                shown.add('INT')
            elif sig != signal.SIGPIPE and sig not in shown:
                shown.add(sig)
                desc = signal.strsignal(sig) or sc.signame(sig)
                if not desc.endswith(str(sig)):         # no macOS já vem "Segmentation fault: 11"
                    desc += f': {sig}'
                core = ' (core dumped)' if os.WCOREDUMP(p.status) else ''
                self.err(f'{desc}{core}\n')

    # ------------------------------------------------------------ redirecionamentos

    def apply_redirects(self, redirects, saved=None):
        """Aplica os redirecionamentos com open()/dup2().

        Se `saved` for um dict, guarda uma cópia de cada fd alterado para que
        restore_fds() desfaça tudo (usado por builtins que rodam no próprio shell).
        """
        for r in redirects:
            op = r.op
            fd = r.fd if r.fd is not None else (0 if op in _INPUT_OPS else 1)

            if op in ('<<', '<<<'):
                if op == '<<':
                    content = self.expander.expand_string(r.heredoc.parts)
                else:
                    content = self.expander.expand_string(r.target) + '\n'
                self._dup_onto(self._tempfd(content), fd, saved)
                continue

            target = self.expander.expand_string(r.target)
            if op in ('>&', '<&'):
                if target == '-':                   # 2>&- fecha o descritor
                    self._save(fd, saved)
                    try:
                        sc.close(fd)
                    except OSError:
                        pass
                    continue
                if target.isdigit():                # 2>&1 duplica o descritor 1 no 2
                    self._save(fd, saved)
                    try:
                        sc.dup2(int(target), fd)
                    except OSError:
                        raise RedirectError(f'{target}: descritor inválido') from None
                    continue
                if op == '>&' and r.fd is None:     # >&arquivo == &>arquivo
                    op = '&>'
                else:
                    raise RedirectError(f'{target}: redirecionamento ambíguo')

            try:
                newfd = sc.open(target, _OPEN_FLAGS[op], 0o666)
            except OSError as e:
                raise RedirectError(f'{target}: {e.strerror}') from None
            if op in ('&>', '&>>'):                 # stdout e stderr para o mesmo arquivo
                self._save(1, saved)
                self._save(2, saved)
                sc.dup2(newfd, 1)
                sc.dup2(newfd, 2)
                sc.close(newfd)
            else:
                self._dup_onto(newfd, fd, saved)

    def _dup_onto(self, newfd, fd, saved):
        if newfd == fd:                             # open() reutilizou o número (estava fechado)
            if saved is not None and fd not in saved:
                saved[fd] = None
            os.set_inheritable(fd, True)
            return
        self._save(fd, saved)
        sc.dup2(newfd, fd)
        sc.close(newfd)

    @staticmethod
    def _save(fd, saved):
        if saved is None or fd in saved:
            return
        try:
            saved[fd] = sc.dup_high(fd)
        except OSError:
            saved[fd] = None                        # estava fechado: fechar de novo ao restaurar

    @staticmethod
    def restore_fds(saved):
        for fd, copy in saved.items():
            try:
                if copy is None:
                    sc.close(fd)
                else:
                    sc.dup2(copy, fd)
                    sc.close(copy)
            except OSError:
                pass
        saved.clear()

    @staticmethod
    def _tempfd(content):
        """Heredoc: grava o texto num arquivo temporário já apagado e volta ao início."""
        fd, path = tempfile.mkstemp(prefix='msh-heredoc-')
        sc.unlink(path)                             # o arquivo some, mas o fd continua válido
        data = content.encode('utf-8', 'replace')
        while data:
            data = data[os.write(fd, data):]
        sc.lseek(fd, 0, os.SEEK_SET)
        return fd

    # ------------------------------------------------------------ substituição de comando

    def command_substitution(self, source):
        """$(cmd): roda `cmd` num filho com stdout ligado a um pipe e lê o resultado."""
        try:
            tree = parse(source, self.aliases)
        except ShellSyntaxError as e:
            raise ExpansionError(f'$({source}): {e}') from None
        output, code = self._capture(lambda: self.run_list(tree))
        self._cmdsub_status = code
        self.last_status = code
        return output.rstrip('\n')

    def capture_argv(self, argv):
        """Executa um programa externo e devolve (saída, status) — usado por `ptree`."""
        return self._capture(lambda: self.exec_external(argv, {}))

    def _capture(self, child_main):
        r, w = sc.pipe()
        self._flush()
        pid = sc.fork()
        if pid == 0:
            status = 1
            try:
                sc.close(r)
                sc.dup2(w, 1)
                sc.close(w)
                self._enter_subshell()
                status = child_main()
            except ShellExit as e:
                status = e.code
            except ShellError as e:
                self.error(e)
            except KeyboardInterrupt:
                status = 130
            except BaseException:                   # noqa: BLE001
                traceback.print_exc()
            finally:
                self._exit_child(status or 0)
        sc.close(w)
        chunks = []
        try:
            while True:
                data = os.read(r, 65536)
                if not data:
                    break
                chunks.append(data)
        finally:
            sc.close(r)
            _, status = sc.waitpid(pid, 0)
        return b''.join(chunks).decode('utf-8', 'replace'), exit_code(status)

    # ------------------------------------------------------------ busca de comandos

    def find_command(self, name, count=True):
        """Procura `name` nos diretórios do PATH (o que execvp faria), com cache."""
        if '/' in name:
            return name if os.path.exists(name) else None
        entry = self.path_cache.get(name)
        if entry and os.access(entry[0], os.X_OK):
            entry[1] += count
            return entry[0]
        for d in self.vars.get('PATH', '').split(':'):
            candidate = os.path.join(d or '.', name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                if count:
                    self.path_cache[name] = [candidate, 1]
                return candidate
        return None

    def _prehash(self, cmd):
        """Resolve o caminho no pai, para o `hash` do shell lembrar dele."""
        if isinstance(cmd, SimpleCommand) and cmd.words and cmd.words[0].is_plain:
            name = cmd.words[0].raw
            if name not in BUILTINS and '/' not in name:
                self.find_command(name)

    def path_executables(self):
        path = self.vars.get('PATH', '')
        if path != self._exe_key:
            names = set()
            for d in path.split(':'):
                try:
                    names.update(os.listdir(d or '.'))
                except OSError:
                    pass
            self._exe_key, self._exe_names = path, names
        return self._exe_names

    def _suggestion(self, name):
        """'Você quis dizer...?' — distância de edição com transposição (sl -> ls)."""
        candidates = set(BUILTINS) | set(self.aliases) | self.path_executables()
        limit = 1 if len(name) <= 4 else 2
        scored = []
        for cand in candidates:
            if abs(len(cand) - len(name)) <= limit and cand != name:
                d = _edit_distance(name, cand)
                if d <= limit:
                    scored.append((d, cand))
        close = [c for _, c in sorted(scored)[:3]]
        if not close:
            close = difflib.get_close_matches(name, candidates, n=3, cutoff=0.8)
        if not close:
            return ''
        return ' — você quis dizer: ' + ', '.join(self.paint(c, 'bold', fd=2) for c in close) + '?'

    # ------------------------------------------------------------ diagnóstico

    def trace_cmd(self, argv):
        if self.options.xtrace:
            self.err(self.paint('+ ', 'gray', fd=2) + ' '.join(shlex.quote(a) for a in argv) + '\n')

    def report_time(self, real, job, ru0):
        """Saída do `time`: tempos + recursos que o kernel contabilizou (rusage)."""
        rusages = [p.rusage for p in job.procs if p.rusage] if job else []
        if rusages:
            user = sum(r.ru_utime for r in rusages)
            sys_ = sum(r.ru_stime for r in rusages)
            maxrss = max(r.ru_maxrss for r in rusages)
            vcsw = sum(r.ru_nvcsw for r in rusages)
            ivcsw = sum(r.ru_nivcsw for r in rusages)
            minflt = sum(r.ru_minflt for r in rusages)
            majflt = sum(r.ru_majflt for r in rusages)
            source = f'wait4() de {len(rusages)} processo(s)'
        else:
            ru1 = resource.getrusage(resource.RUSAGE_SELF)
            user, sys_ = ru1.ru_utime - ru0.ru_utime, ru1.ru_stime - ru0.ru_stime
            maxrss = ru1.ru_maxrss
            vcsw, ivcsw = ru1.ru_nvcsw - ru0.ru_nvcsw, ru1.ru_nivcsw - ru0.ru_nivcsw
            minflt, majflt = ru1.ru_minflt - ru0.ru_minflt, ru1.ru_majflt - ru0.ru_majflt
            source = 'getrusage() do próprio shell (builtin, sem fork)'
        rss = maxrss if sys.platform == 'darwin' else maxrss * 1024   # macOS: bytes; Linux: KiB
        paint = colors.painter(2)

        def fmt(seconds):
            return f'{int(seconds // 60)}m{seconds % 60:.3f}s'

        lines = [
            '',
            f"{paint('real', 'bold')}   {fmt(real)}",
            f"{paint('user', 'bold')}   {fmt(user)}   {paint('(CPU em modo usuário)', 'gray')}",
            f"{paint('sys', 'bold')}    {fmt(sys_)}   {paint('(CPU em modo kernel: syscalls)', 'gray')}",
            paint(f'── recursos ({source}) ──', 'gray'),
            f'memória máx. (RSS)   {_human(rss)}'
            + (paint('  (no Linux o pico sobrevive ao execve: inclui o filho Python antes do exec)', 'gray')
               if rusages and sys.platform.startswith('linux') else ''),
            f'trocas de contexto   {vcsw} voluntárias · {ivcsw} involuntárias (preempção)',
            f'page faults          {minflt} menores · {majflt} maiores (precisaram de disco)',
        ]
        self.err('\n'.join(lines) + '\n')

    # ------------------------------------------------------------ fim

    def shutdown(self):
        """Ao sair: jobs parados recebem SIGHUP + SIGCONT (senão ficariam parados para sempre)."""
        for job in list(self.jobs):
            if job.is_stopped():
                try:
                    self.signal_job(job, signal.SIGHUP)
                    self.signal_job(job, signal.SIGCONT)
                except OSError:
                    pass


def _edit_distance(a, b):
    """Distância de Damerau-Levenshtein (versão OSA): inserção, remoção, troca e transposição."""
    prev2, prev = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def _human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n} B'
        n /= 1024
    return f'{n} B'
