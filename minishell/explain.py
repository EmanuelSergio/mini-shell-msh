"""
`explain`: mostra a árvore sintática (AST) de um comando e o plano de chamadas de
sistema que o shell vai fazer para executá-lo — sem executar nada.
"""
from . import colors
from .commands import BUILTINS
from .lexer import Arith, CmdSub, Param, Tilde
from .nodes import AndOr, CommandList, ListItem, Pipeline, SimpleCommand, Subshell

_REDIR_DESC = {
    '<': ('0', 'open(O_RDONLY)'),
    '>': ('1', 'open(O_WRONLY|O_CREAT|O_TRUNC)'),
    '>|': ('1', 'open(O_WRONLY|O_CREAT|O_TRUNC)'),
    '>>': ('1', 'open(O_WRONLY|O_CREAT|O_APPEND)'),
    '&>': ('1', 'open(O_WRONLY|O_CREAT|O_TRUNC)'),
    '&>>': ('1', 'open(O_WRONLY|O_CREAT|O_APPEND)'),
}


def explain(sh, tree):
    paint = colors.painter(1)
    lines = [paint('Árvore sintática (AST)', 'bold', 'yellow')]
    _render(_node(sh, tree, paint), '', True, lines, root=True)
    lines += ['', paint('Plano de execução (chamadas de sistema)', 'bold', 'yellow')]
    for item in tree.items:
        _plan_item(sh, item, lines, paint)
    return '\n'.join(lines) + '\n'


# ============================================================ árvore

def _render(node, prefix, last, lines, root=False):
    label, children = node
    if root:
        lines.append(label)
        child_prefix = ''
    else:
        lines.append(prefix + ('└── ' if last else '├── ') + label)
        child_prefix = prefix + ('    ' if last else '│   ')
    for k, child in enumerate(children):
        _render(child, child_prefix, k == len(children) - 1, lines)


def _node(sh, n, paint):
    if isinstance(n, CommandList):
        return paint('Lista de comandos', 'bold'), [_node(sh, i, paint) for i in n.items]
    if isinstance(n, ListItem):
        label, children = _node(sh, n.node, paint)
        if n.background:
            label += paint('  [&] segundo plano: o shell não espera', 'magenta')
        return label, children
    if isinstance(n, AndOr):
        if not n.rest:
            return _node(sh, n.first, paint)
        children = [_node(sh, n.first, paint)]
        for op, pipe in n.rest:
            label, sub = _node(sh, pipe, paint)
            cond = 'se o anterior deu certo' if op == '&&' else 'se o anterior falhou'
            children.append((paint(op, 'bold', 'magenta') + f' {label} ' + paint(f'({cond})', 'gray'), sub))
        return paint('Lista E/OU', 'bold'), children
    if isinstance(n, Pipeline):
        flags = (' time' if n.timed else '') + (' !' if n.negate else '')
        if len(n.commands) == 1 and not flags:
            return _node(sh, n.commands[0], paint)
        k = len(n.commands)
        label = paint('Pipeline', 'bold', 'cyan') + f' — {k} processo(s), {k - 1} pipe(s)'
        if flags:
            label += paint(f'  [{flags.strip()}]', 'magenta')
        return label, [_node(sh, c, paint) for c in n.commands]
    if isinstance(n, Subshell):
        children = [_node(sh, i, paint) for i in n.body.items] + [_redir_node(r, paint) for r in n.redirects]
        return paint('Subshell ( )', 'bold', 'cyan') + paint('  fork() sem exec: cópia do shell', 'gray'), children
    if isinstance(n, SimpleCommand):
        children = [(paint('atribuição ', 'gray') + f'{a.name}={a.value.raw}', []) for a in n.assigns]
        for w in n.words:
            kinds = _expansions(w)
            if kinds:
                children.append((paint('expansão ', 'gray') + f'{w.raw}  →  ' + ', '.join(kinds), []))
        children += [_redir_node(r, paint) for r in n.redirects]
        if not n.words:
            return paint('Atribuição', 'bold', 'green'), children
        name = n.words[0].raw
        return (paint('Comando ', 'bold', 'green') + ' '.join(w.raw for w in n.words)
                + '  ' + paint(f'({_kind(sh, name)})', 'gray')), children
    return repr(n), []


def _redir_node(r, paint):
    if r.op == '<<':
        return paint('redir ', 'gray') + f'<<{r.heredoc.delim}  (heredoc: arquivo temporário → fd 0)', []
    fd = '' if r.fd is None else str(r.fd)
    space = '' if r.op in ('>&', '<&') else ' '
    return paint('redir ', 'gray') + f'{fd}{r.op}{space}{r.target.raw}', []


def _expansions(word):
    kinds = []
    for p in word.parts:
        if isinstance(p, Param):
            kinds.append(f'variável ${p.name}')
        elif isinstance(p, CmdSub):
            kinds.append(f'substituição de comando $({p.source})')
        elif isinstance(p, Arith):
            kinds.append('aritmética $(( ))')
        elif isinstance(p, Tilde):
            kinds.append('til → HOME')
    if any(getattr(p, 'text', None) and not p.quoted and any(c in p.text for c in '*?[') for p in word.parts):
        kinds.append('glob (lista de arquivos)')
    if any(getattr(p, 'text', None) and not p.quoted and '{' in p.text and ('..' in p.text or ',' in p.text)
           for p in word.parts):
        kinds.append('expansão de chaves')
    return kinds


def _kind(sh, name):
    if name in sh.aliases:
        return f'alias → {sh.aliases[name]}'
    if name in BUILTINS:
        return 'builtin'
    path = sh.find_command(name, count=False) if '$' not in name else None
    return path or 'programa externo (não encontrado no PATH)'


# ============================================================ plano de syscalls

def _plan_item(sh, item, lines, paint):
    node = item.node
    background, jc, indent = item.background, sh.job_control, ''
    if background and node.rest:
        lines.append(paint('▸ ', 'cyan') + f'{node.text} &')
        lines.append('    fork() → um subshell (cópia do shell) roda a lista E/OU; o shell volta ao prompt')
        lines.append('    dentro do subshell:')
        background, jc, indent = False, False, '    '
    pipes = [(None, node.first)] + list(node.rest)
    for op, pipe in pipes:
        cond = ''
        if op:
            cond = paint(f'  (só {"se $? == 0" if op == "&&" else "se $? != 0"})', 'gray')
        lines.append(indent + paint('▸ ', 'cyan') + pipe.text + (' &' if background else '') + cond)
        _plan_pipeline(sh, pipe, background, jc, lambda text: lines.append(indent + text), paint)


def _plan_pipeline(sh, pipe, background, jc, step, paint):
    cmds = pipe.commands
    single = cmds[0] if len(cmds) == 1 else None
    if (isinstance(single, SimpleCommand) and not background and single.words
            and single.words[0].raw in BUILTINS):
        step('    builtin: roda no próprio processo do shell ' + paint('(sem fork, sem exec)', 'green'))
        if single.redirects:
            step('    fcntl(fd, F_DUPFD_CLOEXEC) salva os fds; dup2() aplica; depois restaura')
        return
    if isinstance(single, SimpleCommand) and not single.words:
        step('    só atribuição de variável: nenhum processo é criado')
        return
    if pipe.timed:
        step('    time: marca o relógio; o wait4() devolve o rusage de cada filho')
    for i, cmd in enumerate(cmds):
        last = i == len(cmds) - 1
        if not last:
            step(f'    pipe()                     → p{i + 1} = [leitura, escrita]')
        step(f'    fork()                     → filho {i + 1}')
        child = []
        if jc:
            child.append('setpgid(0, pgid)' + (' ← líder do grupo' if i == 0 else ''))
            if not background:
                child.append('tcsetpgrp(0, pgid)  (o grupo ganha o terminal)')
        if i > 0:
            child.append(f'dup2(p{i}[leitura], 0)   stdin ← pipe anterior')
        if not last:
            child.append(f'dup2(p{i + 1}[escrita], 1)   stdout → próximo pipe')
        redirects = cmd.redirects if hasattr(cmd, 'redirects') else []
        for r in redirects:
            child.append(_plan_redirect(r))
        if isinstance(cmd, Subshell):
            child.append('executa a lista interna (fork sem exec) e termina com _exit()')
        elif cmd.words and cmd.words[0].raw in BUILTINS:
            child.append(f'roda o builtin {cmd.words[0].raw} no filho (fork sem exec) e _exit()')
        elif cmd.words:
            name = cmd.words[0].raw
            path = sh.find_command(name, count=False) if '$' not in name else None
            child.append(f'execve("{path or name}", [{", ".join(w.raw for w in cmd.words)}])')
        for c in child:
            step(paint('      filho: ', 'gray') + c)
        closes = []
        if i > 0:
            closes.append(f'p{i}[leitura]')
        if not last:
            closes.append(f'p{i + 1}[escrita]')
        if closes:
            step(paint('      pai:   ', 'gray') + 'close(' + '), close('.join(closes) + ')  (senão o leitor nunca vê EOF)')
    if background:
        step('    pai: registra o job e NÃO espera (wait4 com WNOHANG antes de cada prompt)')
    else:
        extra = 'tcsetpgrp(0, pgid); ' if jc else ''
        step(f'    pai: {extra}wait4(-1, WUNTRACED) até todos terminarem ou pararem (Ctrl+Z)')
        if jc:
            step('    pai: tcsetpgrp(0, pgid_do_shell)  (o shell pega o terminal de volta)')


def _plan_redirect(r):
    if r.op == '<<':
        return 'mkstemp() + unlink() + write() + lseek(0) → dup2(tmp, 0)   heredoc'
    if r.op == '<<<':
        return 'arquivo temporário com o texto → dup2(tmp, 0)   here-string'
    if r.op in ('>&', '<&'):
        fd = r.fd if r.fd is not None else (1 if r.op == '>&' else 0)
        if r.target.raw == '-':
            return f'close({fd})'
        return f'dup2({r.target.raw}, {fd})'
    default_fd, call = _REDIR_DESC[r.op]
    fd = str(r.fd) if r.fd is not None else default_fd
    target = f'open("{r.target.raw}", {call[5:-1]})'
    if r.op in ('&>', '&>>'):
        return f'{target} → dup2(fd, 1) e dup2(fd, 2)'
    return f'{target} → dup2(fd, {fd})'
