"""
Testes do msh. Rode com:   python3 -m unittest discover -s tests -v

A maior parte dos testes executa `msh -c '...'` e confere a saída. O subprocess
aqui é só do *harness* de teste — o shell em si não usa subprocess.
"""
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MSH = os.path.join(ROOT, 'msh')
sys.path.insert(0, ROOT)

from minishell.errors import IncompleteInput, ShellSyntaxError  # noqa: E402
from minishell.expand import arith_eval, brace_expand  # noqa: E402
from minishell.lexer import CmdSub, Lit, Param, tokenize  # noqa: E402
from minishell.nodes import Pipeline, SimpleCommand, Subshell  # noqa: E402
from minishell.parser import parse  # noqa: E402


class ShellTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='msh-test-')
        self.env = dict(os.environ, NO_COLOR='1', MSH_HISTFILE=os.path.join(self.tmp, 'hist'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_msh(self, script, *args, stdin=None):
        return subprocess.run([sys.executable, MSH, '-c', script, *args], cwd=self.tmp, env=self.env,
                              input=stdin, capture_output=True, text=True, timeout=20)

    def out(self, script, *args, **kw):
        return self.run_msh(script, *args, **kw).stdout


# ====================================================================== lexer / parser

class LexerParserTests(unittest.TestCase):
    def test_quotes_and_parts(self):
        toks = tokenize('''echo 'a $b' "c $d" e\\ f''')
        words = [t.word for t in toks if t.kind == 'WORD']
        self.assertEqual(words[1].parts, [Lit('a $b', True)])
        self.assertEqual(words[2].parts, [Lit('c ', True), Param('d', True)])
        self.assertEqual(words[3].parts, [Lit('e'), Lit(' ', True), Lit('f')])

    def test_operators_and_io_numbers(self):
        kinds = [(t.kind, t.value) for t in tokenize('a 2>&1 | b >> f &')]
        self.assertEqual(kinds, [('WORD', 'a'), ('IO_NUMBER', '2'), ('OP', '>&'), ('WORD', '1'),
                                 ('OP', '|'), ('WORD', 'b'), ('OP', '>>'), ('WORD', 'f'),
                                 ('OP', '&'), ('EOF', '')])

    def test_command_substitution_nested(self):
        word = tokenize('x$(echo $(date) ")")')[0].word
        self.assertIsInstance(word.parts[1], CmdSub)
        self.assertEqual(word.parts[1].source, 'echo $(date) ")"')

    def test_incomplete_input(self):
        for src in ('echo "abc', "echo 'x", 'ls |', 'a &&', '(echo', 'cat <<EOF\nabc', 'echo $(ls', 'echo \\'):
            with self.subTest(src=src):
                with self.assertRaises(IncompleteInput):
                    parse(src)

    def test_syntax_errors(self):
        for src in ('| ls', 'ls ;;', 'ls >', '()', 'echo )'):
            with self.subTest(src=src):
                with self.assertRaises(ShellSyntaxError):
                    parse(src)

    def test_ast_shape(self):
        tree = parse('a | b > f && (c; d) &')
        item = tree.items[0]
        self.assertTrue(item.background)
        first = item.node.first
        self.assertIsInstance(first, Pipeline)
        self.assertEqual(len(first.commands), 2)
        self.assertEqual(first.commands[1].redirects[0].op, '>')
        op, second = item.node.rest[0]
        self.assertEqual(op, '&&')
        self.assertIsInstance(second.commands[0], Subshell)

    def test_assignment_and_alias(self):
        tree = parse('X=1 Y="a b" cmd arg', {})
        cmd = tree.items[0].node.first.commands[0]
        self.assertIsInstance(cmd, SimpleCommand)
        self.assertEqual([a.name for a in cmd.assigns], ['X', 'Y'])
        tree = parse('ll -a', {'ll': 'ls -l'})
        self.assertEqual([w.raw for w in tree.items[0].node.first.commands[0].words], ['ls', '-l', '-a'])

    def test_alias_recursion_is_stopped(self):
        tree = parse('ls', {'ls': 'ls -G'})
        self.assertEqual([w.raw for w in tree.items[0].node.first.commands[0].words], ['ls', '-G'])


class ExpansionUnitTests(unittest.TestCase):
    def test_brace(self):
        self.assertEqual(brace_expand('a{b,c}d'), ['abd', 'acd'])
        self.assertEqual(brace_expand('{1..3}'), ['1', '2', '3'])
        self.assertEqual(brace_expand('{01..03}'), ['01', '02', '03'])
        self.assertEqual(brace_expand('{a..c}{1,2}'), ['a1', 'a2', 'b1', 'b2', 'c1', 'c2'])
        self.assertEqual(brace_expand('{}'), ['{}'])
        self.assertEqual(brace_expand('x{a,{b,c}}'), ['xa', 'xb', 'xc'])

    def test_arith(self):
        look = {'x': '5', 'y': ''}.get
        self.assertEqual(arith_eval('x * 2 + 1', look), 11)
        self.assertEqual(arith_eval('7 / 2', look), 3)
        self.assertEqual(arith_eval('-7 / 2', look), -3)            # trunca como em C
        self.assertEqual(arith_eval('-7 % 2', look), -1)
        self.assertEqual(arith_eval('x > 3 && y == 0', look), 1)
        self.assertEqual(arith_eval('!x', look), 0)
        self.assertEqual(arith_eval('x > 3 ? 10 : 20', look), 10)
        self.assertAlmostEqual(arith_eval('1.5 * 2', look), 3.0)
        with self.assertRaises(Exception):
            arith_eval('__import__("os")', look)


# ====================================================================== execução

class BasicTests(ShellTestCase):
    def test_echo_and_quotes(self):
        self.assertEqual(self.out('''echo "a  b" 'c $HOME' \\$x ""'''), 'a  b c $HOME $x \n')

    def test_variables(self):
        out = self.out('X=5; echo $X ${X}y ${NADA:-padrao} ${#X}; unset X; echo "[$X]"')
        self.assertEqual(out, '5 5y padrao 1\n[]\n')

    def test_positional(self):
        out = self.out('echo $# "$1"; printf "<%s>" "$@"; echo', 'nome', 'um dois', 'tres')
        self.assertIn('2 um dois', out)
        self.assertIn('<um dois><tres>', out)

    def test_arithmetic_and_substitution(self):
        self.assertEqual(self.out('echo $((2**10)) $(echo a $(echo b)) `echo c`'), '1024 a b c\n')

    def test_word_splitting(self):
        out = self.out('X="a   b"; printf "<%s>" $X; echo; printf "<%s>" "$X"; echo')
        self.assertEqual(out, '<a><b>\n<a   b>\n')

    def test_and_or_sequence(self):
        self.assertEqual(self.out('false && echo no || echo yes; true && echo ok'), 'yes\nok\n')

    def test_negation_and_status(self):
        self.assertEqual(self.out('! false; echo $?; false; echo $?'), '0\n1\n')

    def test_exit_code(self):
        self.assertEqual(self.run_msh('exit 7').returncode, 7)
        self.assertEqual(self.run_msh('(exit 3); echo $?').stdout, '3\n')

    def test_cd(self):
        out = self.out('mkdir d; cd d; pwd; cd -; cd /; pwd')
        lines = out.splitlines()
        self.assertTrue(lines[0].endswith('/d'))
        self.assertEqual(lines[2], '/')

    def test_subshell_isolation(self):
        out = self.out('X=1; (X=2; cd /; echo $X $PWD); echo $X; pwd')
        lines = out.splitlines()
        self.assertEqual(lines[0], '2 /')
        self.assertEqual(lines[1], '1')
        self.assertNotEqual(lines[2], '/')

    def test_export_env(self):
        out = self.out('export FOO=bar; BAR=1; sh -c \'echo "$FOO [$BAR]"\'; BAZ=2 sh -c \'echo $BAZ\'; echo "[$BAZ]"')
        self.assertEqual(out, 'bar []\n2\n[]\n')

    def test_command_not_found(self):
        r = self.run_msh('sl; echo $?')
        self.assertEqual(r.stdout, '127\n')
        self.assertIn('comando não encontrado', r.stderr)
        self.assertIn('ls', r.stderr)                           # sugestão

    def test_script_file_with_aliases(self):
        path = os.path.join(self.tmp, 's.msh')
        with open(path, 'w') as f:
            f.write('alias diga="echo diz:"\ndiga oi\necho $0 $1\n')
        r = subprocess.run([sys.executable, MSH, path, 'arg'], cwd=self.tmp, env=self.env,
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.stdout, f'diz: oi\n{path} arg\n')

    def test_stdin_script(self):
        r = subprocess.run([sys.executable, MSH], input='echo a\necho b |\ncat\n', cwd=self.tmp,
                           env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.stdout, 'a\nb\n')


class PipeAndRedirectTests(ShellTestCase):
    def test_pipeline(self):
        self.assertEqual(self.out('printf "b\\na\\nc\\n" | sort | head -n 2'), 'a\nb\n')

    def test_sigpipe_is_reset(self):
        # sem restaurar SIGPIPE no filho, o `yes` nunca morreria (ou reclamaria de EPIPE)
        r = self.run_msh('yes | head -n 3')
        self.assertEqual(r.stdout, 'y\ny\ny\n')
        self.assertEqual(r.stderr, '')

    def test_redirections(self):
        out = self.out('echo um > f; echo dois >> f; cat < f; wc -l < f | tr -d " "')
        self.assertEqual(out, 'um\ndois\n2\n')

    def test_stderr(self):
        out = self.out('ls /nao-existe 2> e; wc -l < e | tr -d " "; ls /nao-existe 2>&1 | wc -l | tr -d " "')
        self.assertEqual(out, '1\n1\n')
        out = self.out('ls /nao-existe . &> both; grep -c nao-existe both')
        self.assertIn('1', out)

    def test_close_fd(self):
        r = self.run_msh('echo oi >&-; echo status=$?')
        self.assertIn('status=', r.stdout)

    def test_heredoc_and_herestring(self):
        out = self.out('N=mundo\ncat <<EOF\nola $N $((1+1))\nEOF\ncat <<\'EOF\'\nsem $N\nEOF\ntr a-z A-Z <<< "x $N"')
        self.assertEqual(out, 'ola mundo 2\nsem $N\nX MUNDO\n')

    def test_builtin_in_pipeline_and_redirect_restore(self):
        out = self.out('echo abc | cat; echo para-arquivo > f; echo tela; cat f')
        self.assertEqual(out, 'abc\ntela\npara-arquivo\n')

    def test_subshell_in_pipeline(self):
        self.assertEqual(self.out('(echo b; echo a) | sort'), 'a\nb\n')

    def test_pipestatus(self):
        self.assertEqual(self.out('true | false | sh -c "exit 7"; echo "$PIPESTATUS $?"'), '0 1 7 7\n')

    def test_pipefail(self):
        self.assertEqual(self.out('false | true; echo $?; set -o pipefail; false | true; echo $?'), '0\n1\n')


class GlobTests(ShellTestCase):
    def test_globs(self):
        out = self.out('touch a.py b.py c.txt; mkdir -p x/y; touch x/y/d.py; '
                       'echo *.py; echo **/*.py; echo *.nada; echo "*.py"; echo {1..3} f{a,b}')
        self.assertEqual(out.splitlines(), ['a.py b.py', 'a.py b.py x/y/d.py', '*.nada', '*.py', '1 2 3 fa fb'])

    def test_tilde(self):
        self.assertEqual(self.out('echo ~ ~/x "~"'), f"{os.environ['HOME']} {os.environ['HOME']}/x ~\n")


class JobTests(ShellTestCase):
    def test_background_and_wait(self):
        out = self.out('sleep 0.2 & P=$!; echo iniciado; wait; echo fim; [ -n "$P" ] && echo tem-pid')
        self.assertEqual(out, 'iniciado\nfim\ntem-pid\n')

    def test_background_and_or(self):
        self.assertEqual(self.out('true && echo em-bg & wait'), 'em-bg\n')

    def test_signal_status(self):
        r = self.run_msh('sh -c "kill -TERM \\$\\$"; echo $?')
        self.assertEqual(r.stdout, '143\n')


class FeatureTests(ShellTestCase):
    def test_python_builtins(self):
        out = self.out('seq 5 | py "sum(map(int, lines))"; printf "ana\\nbo\\n" | pymap "x.upper()" | '
                       'pyfilter "len(x) > 2"; echo "a b c" | pymap "f[2], f[0]"')
        self.assertEqual(out, '15\nANA\nc a\n')

    def test_time(self):
        r = self.run_msh('time sleep 0.1')
        self.assertIn('real', r.stderr)
        self.assertIn('trocas de contexto', r.stderr)

    def test_trace(self):
        r = self.run_msh("trace 'echo oi | cat'")
        self.assertEqual(r.stdout, 'oi\n')
        for call in ('pipe()', 'fork()', 'dup2(', 'execve("', 'wait4('):
            self.assertIn(call, r.stderr)

    def test_explain(self):
        out = self.out("explain 'cat < a | sort > b &'")
        self.assertIn('Pipeline', out)
        self.assertIn('execve', out)
        self.assertIn('segundo plano', out)

    def test_lsfd_in_pipeline(self):
        out = self.out('lsfd | cat')
        self.assertRegex(out, r'1\s+w\s+pipe')

    def test_type_and_help(self):
        out = self.out('type cd time ls')
        self.assertIn('cd é um comando interno', out)
        self.assertIn('time é uma palavra reservada', out)
        self.assertIn('ls é /', out)
        self.assertIn('pymap', self.out('help'))

    def test_xtrace(self):
        r = self.run_msh('set -x; echo "a b"')
        self.assertIn("+ echo 'a b'", r.stderr)

    def test_errexit(self):
        self.assertEqual(self.out('set -e; echo a; false; echo b'), 'a\n')


class NossosComandosTests(ShellTestCase):
    """Comandos criados pelo grupo (minishell/commands/nossos.py)."""

    def test_quemsou_no_shell_e_no_pipeline(self):
        out = self.out('echo "shell=$$"; quemsou; quemsou | cat')
        shell = re.search(r'shell=(\d+)', out).group(1)
        pids = re.findall(r'^PID\s+(\d+)', out, re.M)
        ppids = re.findall(r'^PPID\s+(\d+)', out, re.M)
        self.assertEqual(pids[0], shell)                # sozinho: roda dentro do próprio shell
        self.assertNotEqual(pids[1], shell)             # no pipeline: roda num filho do fork()
        self.assertEqual(ppids[1], shell)               # ...e o pai desse filho é o shell
        self.assertIn('FILHO criado por fork()', out)

    def test_zumbi(self):
        r = self.run_msh('zumbi')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('estado=Z', r.stdout)
        self.assertIn('saiu com código 7', r.stdout)
        self.assertIn('o processo não existe mais', r.stdout)

    def test_zumbi_aparece_no_ptree(self):
        out = self.out('zumbi 2 & sleep 0.8; ptree; wait')
        self.assertRegex(out, r'pid=\d+ pgid=\d+ zumbi')

    def test_orfao(self):
        r = self.run_msh('orfao')
        self.assertEqual(r.returncode, 0, r.stderr)
        before = re.search(r'neto \d+: meu pai é o (\d+)', r.stdout).group(1)
        after = re.search(r'agora meu pai é o (\d+)', r.stdout).group(1)
        self.assertNotEqual(before, after)
        self.assertIn('fui adotado', r.stdout)

    def test_pipecap(self):
        out = self.out('pipecap')
        size = int(re.search(r'capacidade do pipe: (\d+) bytes', out).group(1))
        self.assertGreaterEqual(size, 512)              # o POSIX garante pelo menos PIPE_BUF
        self.assertIn('recusados com EAGAIN', out)
        kernel = re.search(r'F_GETPIPE_SZ\) = (\d+)', out)   # só no Linux
        if kernel:
            self.assertEqual(int(kernel.group(1)), size)

    def test_trace_mostra_as_syscalls(self):
        r = self.run_msh('trace pipecap')
        self.assertIn('F_SETFL, O_NONBLOCK', r.stderr)
        self.assertIn('EAGAIN', r.stderr)

    def test_argumentos_invalidos(self):
        r = self.run_msh('zumbi abc; echo "st=$?"; quemsou x; echo "st=$?"')
        self.assertEqual(r.stdout.count('st=2'), 2)
        self.assertIn('número de segundos inválido', r.stderr)

    def test_help_lista_os_comandos(self):
        out = self.out('help')
        self.assertIn('Comandos do grupo', out)
        for name in ('quemsou', 'zumbi', 'orfao', 'pipecap'):
            self.assertIn(name, out)


# ====================================================================== interativo (pty)

class RegressionTests(ShellTestCase):
    """Bugs encontrados nos testes de portabilidade (histórico vazio, auto-cd com barra)."""

    def run_interactive(self, text):
        # -i força o REPL mesmo com stdin em pipe (sem terminal)
        return subprocess.run([sys.executable, MSH, '-i', '--no-rc', '--no-banner'], cwd=self.tmp,
                              env=self.env, input=text, capture_output=True, text=True, timeout=20)

    def test_history_is_written_on_first_session(self):
        hist = self.env['MSH_HISTFILE']
        self.assertFalse(os.path.exists(hist))
        self.run_interactive('echo um\necho dois\nexit\n')
        with open(hist, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('echo um', text)
        self.assertIn('echo dois', text)

    def test_history_persists_between_sessions(self):
        self.run_interactive('echo primeira\nexit\n')
        out = self.run_interactive('history\nexit\n').stdout
        self.assertIn('echo primeira', out)

    def test_autocd_with_slash(self):
        destino = os.path.realpath(os.path.join(self.tmp, 'sub'))
        os.mkdir(destino)
        for alvo in ('sub', './sub', destino):
            out = self.run_interactive(f'{alvo}\npwd\nexit\n').stdout
            # a saída do pwd vem colada ao prompt ("msh❯ /caminho"), por isso endswith
            self.assertTrue(any(l.endswith(destino) for l in out.splitlines()),
                            f'auto-cd falhou para {alvo!r}; saída: {out!r}')


class InteractiveTests(ShellTestCase):
    """Controle de jobs de verdade: precisa de um terminal (pseudo-terminal)."""

    def spawn(self):
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.tmp)
            os.execve(sys.executable, [sys.executable, MSH, '--no-rc', '--no-banner'], self.env)
        self.addCleanup(self._kill, pid, fd)
        self.fd, self.buf = fd, b''
        self.expect('msh')
        return pid

    @staticmethod
    def _kill(pid, fd):
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except OSError:
            pass
        os.close(fd)

    def send(self, text):
        os.write(self.fd, text.encode())

    def pump(self, seconds):
        """Espera lendo o pty. Sem ler, o shell trava: o readline usa tcsetattr(TCSADRAIN),
        que aguarda a saída ser consumida pelo lado mestre (o "emulador de terminal")."""
        end = time.time() + seconds
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    self.buf += os.read(self.fd, 4096)
                except OSError:
                    return

    def expect(self, pattern, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            # tira cores, sequências de controle do GNU readline (ex.: bracketed paste) e \r
            text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]|\r', '', self.buf.decode('utf-8', 'replace'))
            m = re.search(pattern, text)
            if m:
                self.buf = text[m.end():].encode()
                return m
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    self.buf += os.read(self.fd, 4096)
                except OSError:
                    break
        self.fail(f'não apareceu {pattern!r}; saída: {self.buf.decode("utf-8", "replace")!r}')

    def prompt(self):
        return self.expect('msh❯ ')

    def wait_exit(self, pid, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                return status
            self.pump(0.05)
        self.fail('o shell não terminou')

    def test_ctrl_z_fg_bg(self):
        self.spawn()
        self.prompt()
        self.send('sleep 30\n')
        self.pump(0.5)
        self.send('\x1a')                              # Ctrl+Z para o job
        self.expect(r'\[1\]\+\s+Parado\s+sleep 30')
        self.prompt()
        self.send('bg\n')
        self.expect(r'\[1\]\+ sleep 30 &')
        self.prompt()
        self.send('jobs\n')
        self.expect(r'Rodando\s+sleep 30 &')
        self.prompt()
        self.send('fg\n')
        self.expect(r'fg\r?\nsleep 30')
        self.pump(0.5)
        self.send('\x03')                              # Ctrl+C mata só o job
        self.prompt()
        self.send('echo status=$?\n')
        self.expect(r'\nstatus=130')

    def test_ctrl_c_at_prompt_and_exit(self):
        pid = self.spawn()
        self.prompt()
        self.pump(0.3)          # deixa o readline terminar de preparar o terminal
        self.send('\x03')
        self.prompt()
        self.send('echo vivo\n')
        self.expect(r'\nvivo')
        self.prompt()
        self.send('exit 4\n')
        self.assertEqual(os.WEXITSTATUS(self.wait_exit(pid)), 4)

    def test_multiline_and_history(self):
        self.spawn()
        self.prompt()
        self.send('echo "a\n')
        self.send('b"\n')
        self.expect(r'\na\r?\nb')
        self.prompt()
        self.send('echo historia\n')
        self.expect(r'\nhistoria')
        self.prompt()
        self.send('!!\n')
        self.expect(r'echo historia\r?\nhistoria')

    def test_nossos_comandos_no_terminal(self):
        self.spawn()
        self.prompt()
        self.send('quemsou\n')
        self.expect(r'TTY\s+/dev/\S+\s+terminal; quem está em primeiro plano é este grupo')
        self.prompt()
        self.send('zumbi 30\n')
        self.expect(r'deixando o zumbi vivo')
        self.pump(0.3)
        self.send('\x03')                              # Ctrl+C no meio: o zumbi tem que ser recolhido
        self.prompt()
        self.send('echo status=$?; ptree\n')
        m = self.expect(r'\nstatus=130([\s\S]*?)o "ps" que aparece')
        self.assertNotIn('zumbi', m.group(1))


if __name__ == '__main__':
    unittest.main()
