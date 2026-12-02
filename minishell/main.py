"""Ponto de entrada: decide o modo (interativo, script, -c, stdin) e inicia o shell."""
import argparse
import os
import sys

from . import __version__, colors
from . import syscalls as sc
from .errors import ShellExit
from .history import History
from .shell import Shell

BANNER = """\
{title} {version} — mini shell em Python falando direto com o kernel
  {help} lista os comandos · {explain} mostra AST + syscalls · {trace} liga o strace embutido
"""


def default_aliases():
    color = '-G' if sys.platform == 'darwin' else '--color=auto'
    return {
        'ls': f'ls {color}',
        'll': 'ls -lh',
        'la': 'ls -A',
        'grep': 'grep --color=auto',
    }


def parse_args(argv):
    ap = argparse.ArgumentParser(prog='msh', description='mini shell POSIX em Python')
    ap.add_argument('-c', dest='command', metavar='CMD', help='executa CMD e sai')
    ap.add_argument('-i', dest='interactive', action='store_true', help='força o modo interativo')
    ap.add_argument('--trace', action='store_true', help='começa com o trace de syscalls ligado')
    ap.add_argument('--no-rc', action='store_true', help='não lê ~/.mshrc')
    ap.add_argument('--no-banner', action='store_true', help='não mostra a mensagem de boas-vindas')
    ap.add_argument('--version', action='version', version=f'msh {__version__}')
    ap.add_argument('script', nargs='?', help='script a executar')
    ap.add_argument('args', nargs=argparse.REMAINDER, help='argumentos do script ($1, $2...)')
    return ap.parse_args(argv)


def _run(sh, fn):
    try:
        fn()
        return sh.last_status
    except ShellExit as e:
        return e.code
    except KeyboardInterrupt:
        return 130


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    sc.setup()
    sc.enable(args.trace)

    if args.command is not None:
        sh = Shell(script_name=args.script or 'msh', args=args.args)
        code = _run(sh, lambda: sh.run_source(args.command))
    elif args.script:
        try:
            with open(args.script, encoding='utf-8') as f:
                text = f.read()
        except OSError as e:
            sys.stderr.write(f'msh: {args.script}: {e.strerror}\n')
            sys.exit(127)
        sh = Shell(script_name=args.script, args=args.args)
        code = _run(sh, lambda: sh.run_source(text))
    elif args.interactive or colors.isatty(0):
        from .repl import repl
        history = History(os.environ.get('MSH_HISTFILE') or os.path.expanduser('~/.msh_history'))
        history.load()
        sh = Shell(interactive=True, history=history)
        sh.init_job_control()
        sh.aliases.update(default_aliases())
        rc = os.path.expanduser('~/.mshrc')
        if not args.no_rc and os.path.isfile(rc):
            _run(sh, lambda: sh.run_source(open(rc, encoding='utf-8').read()))
        if not args.no_banner and 'MSH_NO_BANNER' not in os.environ:
            paint = colors.painter(1)
            sh.out(BANNER.format(title=paint('msh', 'bold', 'cyan'), version=__version__,
                                 help=paint('help', 'bold'), explain=paint("explain 'cmd'", 'bold'),
                                 trace=paint('trace on', 'bold')))
        code = _run(sh, lambda: repl(sh))
        code = sh.last_status if code is None else code
    else:                                        # stdin é um pipe/arquivo: lê comandos de lá
        sh = Shell()
        code = _run(sh, lambda: sh.run_lines(sys.stdin))
    sys.exit(code & 0xFF)
