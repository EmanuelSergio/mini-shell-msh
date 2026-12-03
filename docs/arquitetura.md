# Arquitetura

[← voltar ao README](../README.md)

- [Visão geral](#visão-geral)
- [Módulos](#módulos)
- [Como um pipeline é executado](#como-um-pipeline-é-executado)
- [Armadilhas de SO que o código resolve](#armadilhas-de-so-que-o-código-resolve)
- [Por que Python?](#por-que-python)
- [Mapa das chamadas de sistema](#mapa-das-chamadas-de-sistema)
- [Limitações conhecidas](#limitações-conhecidas)

## Visão geral

O texto digitado passa por três etapas, como no começo de um compilador: o **lexer** corta em tokens, o **parser** monta uma árvore (AST) e o **executor** percorre a árvore criando processos.

```
 texto ──► lexer.py ──► parser.py ──► AST (nodes.py) ──► shell.py (executor)
            tokens       gramática      CommandList          │
            aspas        aliases        AndOr, Pipeline      ├─ expand.py   (variáveis, $(), $(( )), glob, {})
            heredoc                     SimpleCommand        ├─ syscalls.py (fork/exec/pipe/dup2... + trace)
                                        Subshell, Redirect   ├─ jobs.py     (grupos de processos, estados)
                                                             └─ commands/   (builtins)
```

## Módulos

| Arquivo | Responsabilidade |
|---|---|
| [`main.py`](../minishell/main.py) | ponto de entrada: escolhe o modo (interativo, `-c`, script, stdin) |
| [`repl.py`](../minishell/repl.py), [`prompt.py`](../minishell/prompt.py), [`history.py`](../minishell/history.py) | laço interativo, readline, completação, prompt e histórico |
| [`lexer.py`](../minishell/lexer.py) | texto → tokens; resolve aspas, `$...`, heredocs, pede mais linhas quando a entrada está incompleta |
| [`parser.py`](../minishell/parser.py) | descendente recursivo; gramática no topo do arquivo; expande aliases |
| [`nodes.py`](../minishell/nodes.py) | classes da AST |
| [`expand.py`](../minishell/expand.py) | expansões na ordem do POSIX; aritmética segura via `ast` (sem `eval`) |
| [`shell.py`](../minishell/shell.py) | executor: pipelines, redirecionamentos, controle de jobs, `$(...)` |
| [`jobs.py`](../minishell/jobs.py) | `Job`, `Process`, `JobTable` e tradução do status do `wait` |
| [`syscalls.py`](../minishell/syscalls.py) | wrappers das syscalls + trace |
| [`explain.py`](../minishell/explain.py) | desenho da AST e do plano de syscalls |
| [`errors.py`](../minishell/errors.py), [`colors.py`](../minishell/colors.py) | exceções do shell e cores ANSI |
| [`commands/`](../minishell/commands) | builtins: `core`, `jobctl`, `ostools`, `pytools` e `nossos` (comandos do grupo) |

Um builtin é uma função `fn(shell, argv) -> status` registrada com o decorator `@builtin` em [`commands/__init__.py`](../minishell/commands/__init__.py). Sozinho, ele roda no próprio processo do shell; dentro de um pipeline, roda num filho criado por `fork()`, sem `execve()`.

## Como um pipeline é executado

Para `a | b | c` o shell faz, na ordem (é exatamente o que `explain` e `trace` mostram):

1. `pipe()` → p1; `fork()` → filho 1: `setpgid(0,0)`, `tcsetpgrp`, `dup2(p1[w], 1)`, `execve(a)`
2. pai: `setpgid(filho1, filho1)`, `close(p1[w])`
3. `pipe()` → p2; `fork()` → filho 2: `setpgid(0, pgid)`, `dup2(p1[r], 0)`, `dup2(p2[w], 1)`, `execve(b)`
4. pai: `close(p1[r])`, `close(p2[w])`; e assim por diante
5. pai: `tcsetpgrp(0, pgid)`, `wait4(-1, WUNTRACED)` até todos terminarem ou pararem, `tcsetpgrp(0, shell)`

## Armadilhas de SO que o código resolve

Cada uma está comentada no código.

- **Fechar as pontas do pipe no pai.** Se o pai mantiver a ponta de escrita aberta, o leitor nunca recebe EOF e o pipeline trava.
- **`setpgid` no pai *e* no filho.** Quem executar primeiro vence a corrida; assim o grupo sempre existe antes do `tcsetpgrp`.
- **`tcsetpgrp` no filho antes de restaurar os sinais.** Um processo em segundo plano que chama `tcsetpgrp` recebe SIGTTOU; por isso ele ainda está ignorado nesse momento.
- **Restaurar SIGPIPE nos filhos.** O Python ignora SIGPIPE, e sinais *ignorados* sobrevivem ao `execve`. Sem o reset, em `yes | head` o `yes` não morreria.
- **Builtins no próprio processo.** `cd` num filho mudaria o diretório do filho. Por isso builtins sozinhos rodam no shell, com os fds salvos por `fcntl(F_DUPFD_CLOEXEC)` e restaurados depois. Dentro de pipeline rodam num filho (fork sem exec).
- **Heredoc num arquivo já apagado.** `mkstemp` + `unlink` + `lseek(0)`: o fd continua válido e o arquivo some sozinho. Com um pipe, textos maiores que o buffer do kernel travariam o shell.
- **`wait4` em vez de `waitpid`.** Além do status, devolve o `rusage` de cada filho, que alimenta o `time`.
- **`WUNTRACED`/`WCONTINUED`.** Sem eles o shell não percebe que um job foi parado (Ctrl+Z) ou continuado.
- **`$$` é o PID do shell principal**, mesmo dentro de subshells, como no bash.

## Por que Python?

O módulo `os` do Python é uma camada fina sobre a libc: `os.fork()` chama `fork(2)`, `os.execve()` chama `execve(2)`, `os.pipe()` chama `pipe(2)`, `os.wait4()` chama `wait4(2)`. Não há mágica no meio. O shell usa essas funções diretamente, e toda chamada passa por [`syscalls.py`](../minishell/syscalls.py), o que permite ao `trace on` mostrar cada syscall ao vivo, com argumentos e retorno, tanto do shell quanto dos filhos antes do `execve`.

O que o shell **não** usa: `subprocess`, `os.system`, `os.popen`, `os.spawn*`, `os.execvp` (a busca no `PATH` é feita pelo próprio shell, com cache, como o `hash` do bash).

## Mapa das chamadas de sistema

| Syscall | Onde é usada | Para quê |
|---|---|---|
| `fork()` | cada comando externo, cada estágio de pipeline, `( )`, `$( )`, `&` | criar processos |
| `execve()` | filho de um comando externo; builtin `exec` | trocar a imagem do processo pelo programa |
| `pipe()` | `a \| b`, `$(cmd)` | canal entre processos |
| `dup2()` | pipes e redirecionamentos (`<`, `>`, `2>&1`, `&>`) | ligar um fd a outro |
| `open()` / `close()` | redirecionamentos | abrir arquivos e fechar pontas de pipe |
| `fcntl(F_DUPFD_CLOEXEC)` | builtins com redirecionamento | salvar fds do shell e restaurar depois |
| `mkstemp()` + `unlink()` + `lseek()` | heredoc `<<` e here-string `<<<` | arquivo temporário anônimo como stdin |
| `wait4()` | espera de jobs, `time`, notificações | colher filhos e ler o `rusage` (CPU, memória, trocas de contexto) |
| `setpgid()` | todo job | cada pipeline vira um grupo de processos |
| `tcsetpgrp()` / `tcgetpgrp()` | jobs em primeiro plano, `fg` | decidir qual grupo recebe o teclado (Ctrl+C, Ctrl+Z) |
| `tcgetattr()` / `tcsetattr()` | Ctrl+Z e `fg` | salvar/restaurar o modo do terminal de cada job (ex.: vim) |
| `kill()` | `kill`, `fg`, `bg`, saída do shell | enviar sinais (a um PID ou a um grupo inteiro com PID negativo) |
| `sigaction()` (via `signal.signal`) | início do shell e cada filho | shell ignora SIGTSTP/SIGTTOU/SIGTTIN/SIGQUIT; filhos voltam ao padrão |
| `chdir()` | `cd` | mudar o diretório do próprio shell |
| `getrlimit()` / `setrlimit()` | `ulimit` | limites de recursos herdados pelos filhos |
| `umask()` | `umask` | máscara de permissões de arquivos novos |
| `write()` + `fcntl(F_SETFL, O_NONBLOCK)` | `pipecap`, `orfao` | encher um pipe sem bloquear; avisar outro processo |

## Limitações conhecidas

- Não há estruturas de controle (`if`, `while`, `for`, `case`) nem funções: o foco é o modelo de processos.
- Não há `trap` nem `{ ...; }` (agrupamento sem subshell).
- Aliases definidos numa linha só valem a partir da linha seguinte (igual ao bash).
- No macOS o readline é o libedit, que não aceita cor na linha de digitação; a linha de cima do prompt é colorida.
- Não roda no Python nativo do Windows (cmd/PowerShell), só pelo WSL: o Windows não tem `fork()`, `termios`, grupos de processos nem sinais como SIGTSTP.
- No Linux, o RSS máximo mostrado pelo `time` inclui o filho Python antes do `execve` (o kernel preserva o pico através do exec).
