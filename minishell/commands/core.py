"""Builtins básicos: cd, pwd, exit, echo, export, set, alias, history, type, source, exec, read..."""
import os
import re
import shlex
import signal
import sys
import time

from .. import colors
from .. import syscalls as sc
from ..errors import BuiltinError, ShellExit
from . import BUILTINS, CATEGORIES, HELP, builtin

_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*$')
KEYWORDS = ('time', '!')


# ============================================================ navegação

@builtin('cd', 'cd [dir | -]', 'muda o diretório atual (chdir). `cd -` volta ao anterior')
def b_cd(sh, argv):
    if len(argv) > 2:
        raise BuiltinError('argumentos demais')
    show = False
    if len(argv) == 1:
        target = sh.vars.get('HOME')
        if not target:
            raise BuiltinError('HOME não definido')
    elif argv[1] == '-':
        target = sh.vars.get('OLDPWD')
        if not target:
            raise BuiltinError('OLDPWD não definido')
        show = True
    else:
        target = argv[1]
    old = sh.vars.get('PWD') or os.getcwd()
    try:
        sc.chdir(target)
    except OSError as e:
        raise BuiltinError(f'{target}: {e.strerror}') from None
    # PWD "lógico" (preserva links simbólicos, como o bash)
    new = os.path.normpath(os.path.join(old, target))
    try:
        if not os.path.samefile(new, '.'):
            new = os.getcwd()
    except OSError:
        new = os.getcwd()
    sh.set_var('OLDPWD', old, export=True)
    sh.set_var('PWD', new, export=True)
    if show:
        sh.out(new + '\n')
    return 0


@builtin('pwd', 'pwd [-P]', 'mostra o diretório atual (-P: caminho físico, sem links)')
def b_pwd(sh, argv):
    if '-P' in argv[1:]:
        sh.out(os.getcwd() + '\n')
        return 0
    pwd = sh.vars.get('PWD')
    try:
        if not pwd or not os.path.samefile(pwd, '.'):
            pwd = os.getcwd()
    except OSError:
        pwd = os.getcwd()
    sh.out(pwd + '\n')
    return 0


@builtin('exit', 'exit [n]', 'sai do shell com o código n (padrão: $?)')
def b_exit(sh, argv):
    if len(argv) > 2:
        raise BuiltinError('argumentos demais')
    code = sh.last_status
    if len(argv) == 2:
        try:
            code = int(argv[1]) & 0xFF
        except ValueError:
            raise BuiltinError(f'{argv[1]}: argumento numérico necessário', 2) from None
    if sh.interactive and not sh.in_child and sh.jobs.has_stopped() and not sh.warned_stopped:
        sh.warned_stopped = True
        raise BuiltinError('há jobs parados (digite exit de novo para sair mesmo assim)')
    raise ShellExit(code)


# ============================================================ saída simples

_ESCAPES = re.compile(r'\\(x[0-9a-fA-F]{1,2}|0[0-7]{0,3}|[abefnrtv\\c])')
_SIMPLE = {'a': '\a', 'b': '\b', 'e': '\033', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v', '\\': '\\'}


class _StopOutput(Exception):
    pass


def _decode_escapes(s):
    def repl(m):
        code = m.group(1)
        if code == 'c':
            raise _StopOutput
        if code[0] == 'x':
            return chr(int(code[1:], 16))
        if code[0] == '0':
            return chr(int(code[1:] or '0', 8))
        return _SIMPLE[code]
    out = []
    pos = 0
    for m in _ESCAPES.finditer(s):
        out.append(s[pos:m.start()])
        try:
            out.append(repl(m))
        except _StopOutput:
            return ''.join(out), True
        pos = m.end()
    out.append(s[pos:])
    return ''.join(out), False


@builtin('echo', 'echo [-neE] [texto...]', 'escreve os argumentos (-n: sem \\n, -e: interpreta \\n \\t \\e...)')
def b_echo(sh, argv):
    args = argv[1:]
    newline, escapes = True, False
    while args and re.fullmatch(r'-[neE]+', args[0]):
        for flag in args.pop(0)[1:]:
            if flag == 'n':
                newline = False
            elif flag == 'e':
                escapes = True
            else:
                escapes = False
    text = ' '.join(args)
    if escapes:
        text, stop = _decode_escapes(text)
        if stop:
            newline = False
    sh.out(text + ('\n' if newline else ''))
    return 0


@builtin('true', 'true', 'não faz nada, com sucesso (status 0)', aliases=(':',))
def b_true(sh, argv):
    return 0


@builtin('false', 'false', 'não faz nada, com falha (status 1)')
def b_false(sh, argv):
    return 1


# ============================================================ variáveis

def _check_name(name):
    if not _NAME.match(name):
        raise BuiltinError(f"'{name}': nome de variável inválido")


@builtin('export', 'export [NOME[=valor]...]', 'marca variáveis para irem ao ambiente dos filhos (execve)',
         'Variáveis e aliases')
def b_export(sh, argv):
    if len(argv) == 1:
        for name in sorted(sh.exported):
            if name in sh.vars:
                sh.out(f'export {name}={shlex.quote(sh.vars[name])}\n')
        return 0
    for arg in argv[1:]:
        name, eq, value = arg.partition('=')
        _check_name(name)
        if eq:
            sh.set_var(name, value)
        sh.exported.add(name)
    return 0


@builtin('unset', 'unset NOME...', 'remove variáveis', 'Variáveis e aliases')
def b_unset(sh, argv):
    for name in argv[1:]:
        if name in ('-v', '-f'):
            continue
        sh.unset_var(name)
    return 0


_SET_FLAGS = {'x': 'xtrace', 'e': 'errexit'}
_SET_OPTIONS = ('xtrace', 'errexit', 'pipefail')


@builtin('set', 'set [-ex] [+ex] [-o opção] [-- args]',
         'opções do shell: -x mostra comandos, -e sai no erro, -o pipefail; sem args lista variáveis',
         'Variáveis e aliases')
def b_set(sh, argv):
    if len(argv) == 1:
        for name in sorted(sh.vars):
            sh.out(f'{name}={shlex.quote(sh.vars[name])}\n')
        return 0
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg in ('-o', '+o'):
            if i + 1 >= len(argv):
                for opt in _SET_OPTIONS:
                    state = 'on' if getattr(sh.options, opt) else 'off'
                    sh.out(f'{opt:<12}{state}\n')
                return 0
            opt = argv[i + 1]
            if opt not in _SET_OPTIONS:
                raise BuiltinError(f'{opt}: opção inválida (opções: {", ".join(_SET_OPTIONS)})')
            setattr(sh.options, opt, arg == '-o')
            i += 2
            continue
        if arg == '--':
            sh.positional = argv[i + 1:]
            return 0
        if len(arg) > 1 and arg[0] in '-+':
            for flag in arg[1:]:
                if flag not in _SET_FLAGS:
                    raise BuiltinError(f'-{flag}: opção inválida')
                setattr(sh.options, _SET_FLAGS[flag], arg[0] == '-')
            i += 1
            continue
        sh.positional = argv[i:]
        return 0
    return 0


@builtin('alias', "alias [nome='valor'...]", 'cria ou lista apelidos para comandos', 'Variáveis e aliases')
def b_alias(sh, argv):
    if len(argv) == 1:
        for name in sorted(sh.aliases):
            sh.out(f'alias {name}={shlex.quote(sh.aliases[name])}\n')
        return 0
    status = 0
    for arg in argv[1:]:
        name, eq, value = arg.partition('=')
        if eq:
            sh.aliases[name] = value
        elif name in sh.aliases:
            sh.out(f'alias {name}={shlex.quote(sh.aliases[name])}\n')
        else:
            sh.error(f'alias: {name}: não encontrado')
            status = 1
    return status


@builtin('unalias', 'unalias [-a] nome...', 'remove apelidos', 'Variáveis e aliases')
def b_unalias(sh, argv):
    if '-a' in argv:
        sh.aliases.clear()
        return 0
    status = 0
    for name in argv[1:]:
        if sh.aliases.pop(name, None) is None:
            sh.error(f'unalias: {name}: não encontrado')
            status = 1
    return status


@builtin('read', 'read [-r] [-p prompt] [NOME...]', 'lê uma linha da entrada padrão para variáveis',
         'Variáveis e aliases')
def b_read(sh, argv):
    raw, prompt, names = False, None, []
    args = argv[1:]
    while args:
        a = args.pop(0)
        if a == '-r':
            raw = True
        elif a == '-p' and args:
            prompt = args.pop(0)
        else:
            names.append(a)
    names = names or ['REPLY']
    for n in names:
        _check_name(n)
    if prompt and colors.isatty(0):
        sh.err(prompt)
    buf = bytearray()
    eof = False
    while True:                     # byte a byte: não "rouba" dados do pipe além da linha
        b = os.read(0, 1)
        if not b:
            eof = True
            break
        if b == b'\n':
            break
        buf += b
    line = buf.decode('utf-8', 'replace')
    if not raw:
        line = re.sub(r'\\(.)', r'\1', line)
    fields = line.split(None, len(names) - 1) if len(names) > 1 else [line.strip()]
    fields += [''] * (len(names) - len(fields))
    for name, value in zip(names, fields):
        sh.set_var(name, value.strip() if name == names[-1] else value)
    return 1 if eof and not buf else 0


# ============================================================ execução

@builtin('source', 'source arquivo [args...]', 'executa um script dentro do shell atual', aliases=('.',))
def b_source(sh, argv):
    if len(argv) < 2:
        raise BuiltinError('nome de arquivo necessário', 2)
    path = argv[1]
    if '/' not in path and not os.path.exists(path):
        for d in sh.vars.get('PATH', '').split(':'):
            if os.path.isfile(os.path.join(d, path)):
                path = os.path.join(d, path)
                break
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except OSError as e:
        raise BuiltinError(f'{argv[1]}: {e.strerror}') from None
    saved = sh.positional
    if len(argv) > 2:
        sh.positional = argv[2:]
    try:
        return sh.run_source(text)
    finally:
        sh.positional = saved


@builtin('exec', 'exec comando [args...]', 'substitui o shell pelo comando (execve sem fork)')
def b_exec(sh, argv):
    if len(argv) == 1:
        return 0
    path = sh.find_command(argv[1])
    if path is None:
        raise BuiltinError(f'{argv[1]}: comando não encontrado', 127)
    for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN,
                signal.SIGTTOU, signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(sig, signal.SIG_DFL)
    if sh.shell_tmodes is not None:
        sh._set_tmodes(sh.shell_tmodes)
    sys.stdout.flush()
    try:
        sc.execve(path, argv[1:], sh.child_env())
    except OSError as e:
        raise BuiltinError(f'{argv[1]}: {e.strerror}', 126) from None


@builtin('type', 'type nome...', 'diz se o nome é alias, palavra reservada, builtin ou programa')
def b_type(sh, argv):
    status = 0
    for name in argv[1:]:
        if name in sh.aliases:
            sh.out(f'{name} é um alias para {shlex.quote(sh.aliases[name])}\n')
        elif name in KEYWORDS:
            sh.out(f'{name} é uma palavra reservada do shell\n')
        elif name in BUILTINS:
            sh.out(f'{name} é um comando interno do shell (builtin)\n')
        else:
            path = sh.find_command(name)
            if path:
                sh.out(f'{name} é {path}\n')
            else:
                sh.error(f'type: {name}: não encontrado')
                status = 1
    return status


@builtin('hash', 'hash [-r]', 'mostra (ou limpa com -r) o cache de caminhos de comandos do PATH',
         'Sistema operacional')
def b_hash(sh, argv):
    if '-r' in argv:
        sh.path_cache.clear()
        return 0
    if not sh.path_cache:
        sh.out('hash: tabela vazia\n')
        return 0
    paint = colors.painter(1)
    sh.out(paint('acertos  comando', 'bold') + '\n')
    for name, (path, hits) in sorted(sh.path_cache.items(), key=lambda kv: -kv[1][1]):
        sh.out(f'{hits:>7}  {path}\n')
    return 0


# ============================================================ histórico e ajuda

def _fmt_duration(seconds):
    if seconds < 1:
        return f'{seconds * 1000:.0f}ms'
    if seconds < 60:
        return f'{seconds:.1f}s'
    return f'{int(seconds // 60)}m{int(seconds % 60):02d}s'


@builtin('history', 'history [-c] [n]', 'mostra os últimos comandos (com status e duração); -c limpa')
def b_history(sh, argv):
    if '-c' in argv:
        sh.history.clear()
        return 0
    entries = sh.history.entries
    count = len(entries)
    if len(argv) > 1:
        try:
            count = int(argv[1])
        except ValueError:
            raise BuiltinError(f'{argv[1]}: número inválido') from None
    paint = colors.painter(1)
    start = max(0, len(entries) - count)
    for idx in range(start, len(entries)):
        e = entries[idx]
        mark = paint('✔', 'green') if e.status == 0 else paint(f'✘{e.status}', 'red')
        when = time.strftime('%d/%m %H:%M', time.localtime(e.when)) if e.when else '     -     '
        cmd = e.command.replace('\n', paint('⏎', 'gray'))
        sh.out(f'{idx + 1:>5}  {paint(when, "gray")}  {mark:<4} {cmd}'
               + (paint(f'  ({_fmt_duration(e.duration)})', 'gray') if e.duration >= 1 else '') + '\n')
    return 0


_SYNTAX = """\
  cmd1 | cmd2            pipe: stdout de cmd1 vira stdin de cmd2
  cmd > arq  >> arq      redireciona stdout (trunca / acrescenta)
  cmd < arq              stdin vem do arquivo
  cmd 2> err  2>&1  &>   stderr para arquivo / junto com stdout / ambos
  cmd <<EOF ... EOF      heredoc      cmd <<< "texto"   here-string
  cmd &                  roda em segundo plano (job)
  a && b   a || b   a ; b    execução condicional / sequencial
  ( a; b )               subshell (fork sem exec)
  time pipeline          mede tempo e recursos (wait4/rusage)
  ! pipeline             inverte o status
  $VAR ${VAR:-padrão} ${#VAR} $? $$ $! $1 "$@"     variáveis
  $(cmd)  `cmd`          substituição de comando
  $(( 2**10 + 1.5 ))     aritmética (inteiros e ponto flutuante)
  *.py  **/*.py  {a,b}  {1..10}  ~               glob, glob recursivo, chaves, til
  !!  !n  !-2  !prefixo  !$                      histórico
  Ctrl+Z / fg / bg / jobs                        controle de jobs"""


@builtin('help', 'help [comando]', 'mostra esta ajuda')
def b_help(sh, argv):
    paint = colors.painter(1)
    if len(argv) > 1:
        name = argv[1]
        for key, (usage, desc, _, aliases) in HELP.items():
            if name == key or name in aliases:
                sh.out(f"{paint(usage, 'bold')}\n    {desc}\n")
                return 0
        raise BuiltinError(f'{name}: nenhum comando interno com esse nome')
    sh.out(paint('msh', 'bold', 'cyan') + ' — mini shell em Python que usa as syscalls do kernel diretamente\n')
    for category in CATEGORIES:
        rows = [(name, h) for name, h in HELP.items() if h[2] == category]
        if not rows:
            continue
        sh.out('\n' + paint(category, 'bold', 'yellow') + '\n')
        for name, (usage, desc, _, _) in sorted(rows):
            sh.out(f'  {paint(f"{usage:<34}", "cyan")} {desc}\n')
    sh.out('\n' + paint('Sintaxe', 'bold', 'yellow') + '\n' + _SYNTAX + '\n')
    return 0
