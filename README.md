# msh: um mini shell em Python que fala direto com o kernel

`msh` é um shell interativo no estilo POSIX, escrito em Python **sem `subprocess` e sem `os.system`**.
Cada processo, pipe, redirecionamento e troca de dono do terminal é feito com as mesmas
chamadas de sistema que um shell em C usaria: `fork`, `execve`, `pipe`, `dup2`, `wait4`,
`setpgid`, `tcsetpgrp`, `kill`, `open`, `close`...

Por cima disso, o Python permite ferramentas que seriam trabalhosas em C: um **strace embutido**
(`trace on`), um **visualizador de AST e de syscalls** (`explain`), uma **árvore de processos**
com grupos e estados (`ptree`), uma **inspeção de descritores** (`lsfd`) e **estágios de
pipeline escritos em Python** (`pymap`, `pyfilter`, `py`).

```
msh❯ trace 'ls *.py | wc -l'
[shell 5971] pipe() = [4, 5]  (leitura=4, escrita=5)
[shell 5971] fork() = 5977  (novo processo filho)
[filho 5977] dup2(5, 1) = 1
[filho 5977] execve("/bin/ls", ["ls", "a.py", "b.py"], envp[63]) = …
[shell 5971] fork() = 5978  (novo processo filho)
[filho 5978] dup2(4, 0) = 0
[filho 5978] execve("/usr/bin/wc", ["wc", "-l"], envp[63]) = …
[shell 5971] wait4(-1, WUNTRACED) = 5977  (saiu com código 0)
[shell 5971] wait4(-1, WUNTRACED) = 5978  (saiu com código 0)
       2
```

---

## Como rodar

Requisitos: Python 3.8+ em Linux, macOS ou **Windows via WSL**. **Nenhuma dependência externa**, só a biblioteca padrão.
Testado no macOS (Python 3.9) e no Ubuntu 24.04 (Python 3.12) e 22.04 (Python 3.10).

```bash
./msh                       # modo interativo
./msh -c 'ls | wc -l'       # executa um comando e sai
./msh exemplos/demo.msh     # executa um script ($0, $1, $@ funcionam)
echo 'echo oi' | ./msh      # lê comandos da entrada padrão
./msh --trace               # já começa com o trace de syscalls ligado
python3 -m unittest discover -s tests -v    # testes (62)
```

### No Windows (WSL)

O msh é um shell POSIX: usa `fork`, grupos de processos e sinais do Unix, que não existem no
Windows. No Windows ele roda dentro do **WSL** (Windows Subsystem for Linux), que é um Linux de
verdade: o comportamento é o mesmo do Ubuntu.

1. No PowerShell **como administrador**: `wsl --install` e reinicie o computador.
   Isso instala o WSL 2 com Ubuntu, que já vem com o Python 3.
2. Abra o **Ubuntu** pelo menu Iniciar (de preferência dentro do Windows Terminal, que mostra cores e símbolos) e crie o usuário.
3. Dentro do Ubuntu, coloque o projeto **no sistema de arquivos do Linux** (em `~`, não em `/mnt/c/...`):

```bash
sudo apt update && sudo apt install -y git     # se ainda não tiver o git
git clone <url-do-repositorio> ~/mini-shell    # ou: cp -r /mnt/c/Users/<voce>/mini-shell ~/
cd ~/mini-shell
chmod +x msh
./msh
```

Se aparecer `/usr/bin/env: 'python3\r': No such file or directory`, os arquivos foram salvos com
fim de linha do Windows (CRLF). Converta com `sed -i 's/\r$//' msh` (o `.gitattributes` do projeto
evita isso quando o clone é feito pelo git). Scripts `.msh` com CRLF funcionam normalmente.

Dá para abrir direto do PowerShell/cmd, na pasta do projeto: `wsl python3 msh`.

---

## Por que Python, se o trabalho é sobre chamadas de sistema?

O módulo `os` do Python é uma camada fina sobre a libc: `os.fork()` chama `fork(2)`,
`os.execve()` chama `execve(2)`, `os.pipe()` chama `pipe(2)`, `os.wait4()` chama `wait4(2)`.
Não há mágica no meio. O shell usa essas funções diretamente, e toda chamada passa por
[`minishell/syscalls.py`](minishell/syscalls.py), o que permite ao `trace on` mostrar cada
syscall ao vivo, com argumentos e retorno, tanto do shell quanto dos filhos antes do `execve`.

O que o shell **não** usa: `subprocess`, `os.system`, `os.popen`, `os.spawn*`, `os.execvp`
(a busca no `PATH` é feita pelo próprio shell, com cache, como o `hash` do bash).

### Mapa das chamadas de sistema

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

---

## Funcionalidades

### Shell POSIX básico
- Comandos externos com busca no `PATH` e cache (`hash`)
- Pipes com N estágios: `cat f | sort | uniq -c | sort -rn | head`
- Redirecionamentos: `<`, `>`, `>>`, `>|`, `2>`, `2>&1`, `&>`, `&>>`, `>&-` (fecha fd), `3>arq`
- Heredoc `<<EOF` (com e sem expansão: `<<'EOF'`) e here-string `<<<`
- Listas: `;`, `&&`, `||`, `!` (negação), subshell `( ... )`, segundo plano `&`
- Aspas simples, duplas, `\` e continuação de linha; comentários com `#`
- Variáveis e parâmetros: `$VAR`, `${VAR}`, `${VAR:-padrão}`, `${VAR:=x}`, `${VAR:+x}`,
  `${VAR:?erro}`, `${#VAR}`, `$?`, `$$`, `$!`, `$#`, `$0..$9`, `"$@"`, `$RANDOM`, `$SECONDS`, `$PIPESTATUS`
- `VAR=x cmd` (ambiente só para aquele comando), `export`, `unset`
- Substituição de comando `$(...)` e `` `...` `` (aninhável)
- Aritmética `$(( ))` com sintaxe do C (`&&`, `||`, `!`, `a ? b : c`) e **ponto flutuante** (`$((1.5*2))`)
- Glob `*`, `?`, `[abc]` e **glob recursivo** `**/*.py`; chaves `{a,b}`, `{1..10}`, `{01..05}`, `{a..e}`; til `~`, `~usuario`
- Aliases (com expansão recursiva segura), `source`, `exec`, `read`, `set -x`, `set -e`, `set -o pipefail`

### Controle de jobs (o coração da disciplina)
- Cada pipeline roda num **grupo de processos** próprio; o terminal é entregue a ele com `tcsetpgrp`
- **Ctrl+C** mata só o job em primeiro plano; o shell sobrevive
- **Ctrl+Z** para o job; `jobs`, `fg %n`, `bg %n`, `kill %n`, `wait`
- Job em segundo plano que tenta ler do terminal é parado com SIGTTIN (e o shell avisa)
- O modo do terminal de cada job é salvo e restaurado (dá para suspender o `vim` ou o REPL do Python)
- Avisos antes do prompt: `[1]+  Concluído   sleep 5`, `Morto (SIGTERM)`, `Saída 2`
- Mensagens de morte por sinal: `Segmentation fault: 11`, `Terminated: 15`, status `128+N`
- `exit` avisa quando há jobs parados; ao sair, jobs parados recebem SIGHUP + SIGCONT

### Ferramentas didáticas de SO
| Comando | O que mostra |
|---|---|
| `trace on` / `trace off` / `trace 'cmd'` | cada syscall do shell e dos filhos, ao vivo, estilo strace |
| `explain 'cmd'` | a AST do comando e o **plano** de syscalls (pipes, forks, dup2, execve), sem executar |
| `ptree` | árvore de processos a partir do shell com PID, **PGID**, estado (rodando/parado/zumbi) e qual grupo está em primeiro plano |
| `lsfd` | descritores abertos: tente `lsfd`, `lsfd \| cat` (fd 1 vira pipe) e `lsfd 3>/dev/null` |
| `time pipeline` | tempo real/usuário/kernel + **memória máxima, trocas de contexto e page faults** (via `wait4`) |
| `ulimit`, `umask`, `hash` | limites de recursos, máscara de permissões, cache do `PATH` |

### Comandos criados pelo grupo
Ficam em [`minishell/commands/nossos.py`](minishell/commands/nossos.py) e aparecem no `help`
na seção **Comandos do grupo**. Cada um demonstra um conceito de processos:

| Comando | O que demonstra | Syscalls envolvidas |
|---|---|---|
| `quemsou` | PID, PPID, PGID, sessão, usuário e terminal do processo. Compare `quemsou` com `quemsou \| cat`: no pipeline o PID muda, porque o builtin roda num filho criado por `fork()` | `getpid`, `getppid`, `getpgrp`, `getsid`, `tcgetpgrp` |
| `zumbi [segundos]` | o filho termina com `_exit(7)` e fica no estado **Z** até o pai chamar `wait4()`. Com `zumbi 20 &` e depois `ptree`, o zumbi aparece na árvore | `fork`, `_exit`, `wait4` |
| `orfao` | o filho cria um neto e termina; o neto vê o PPID mudar para o processo que o **adotou** (init/launchd ou um subreaper) | `fork`, `pipe`, `write`, `getppid`, `wait4` |
| `pipecap` | mede quantos bytes cabem no buffer de um pipe: escreve com `O_NONBLOCK` até o kernel responder **EAGAIN** (64 KiB no Linux e no macOS) | `pipe`, `fcntl(F_SETFL, O_NONBLOCK)`, `write` |

Com `trace on` (ou `trace orfao`) dá para ver cada `fork`, `write` e `wait4` desses comandos.

### Superpoderes Python
Dentro de um pipeline, estes comandos rodam num filho criado por `fork()` **sem `execve()`**:
o filho é uma cópia do interpretador, lendo do pipe e escrevendo no próximo.

```bash
seq 100 | py 'sum(map(int, lines))'                 # 5050
py '2 ** 100'                                       # inteiros de precisão arbitrária
ls -l | pyfilter 'int(f[4]) > 1000' | pymap 'f[-1], f[4]'   # f = campos da linha
cat log.txt | pymap 'x.upper()' | sort | uniq -c
curl -s https://api.github.com/users/octocat | py 'json.loads(text)["name"]'
py 'Counter(sh("ls").split(".")).most_common(3)'    # sh() roda um comando do msh
```

### Conveniências
- Prompt em duas linhas com diretório (abreviado estilo fish), **branch do git** (lido de `.git/HEAD`,
  sem rodar o git), jobs ativos, tempo do último comando e status de erro
- **Tab** completa comandos, arquivos, `$VARIÁVEIS` e `%jobs`; depois de `cd`, só diretórios
- Histórico persistente em `~/.msh_history` com **status e duração** de cada comando;
  `!!`, `!n`, `!-n`, `!prefixo`, `!$`; comandos iniciados com espaço não são gravados
- `stats`: comandos mais usados, que mais falharam, mais lentos e atividade por hora
- **"Você quis dizer...?"** para comandos não encontrados (distância de Damerau-Levenshtein: `sl` → `ls`, `gti` → `git`)
- **auto-cd**: digitar só o nome de um diretório entra nele (`..` sobe um nível)
- Entrada multilinha: aspas abertas, `|` ou `&&` no fim da linha e heredoc pedem continuação (`…`)
- `~/.mshrc` é lido na inicialização (veja [exemplos/mshrc](exemplos/mshrc))

---

## Arquitetura

```
 texto ──► lexer.py ──► parser.py ──► AST (nodes.py) ──► shell.py (executor)
            tokens       gramática      CommandList          │
            aspas        aliases        AndOr, Pipeline      ├─ expand.py   (variáveis, $(), $(( )), glob, {})
            heredoc                     SimpleCommand        ├─ syscalls.py (fork/exec/pipe/dup2... + trace)
                                        Subshell, Redirect   ├─ jobs.py     (grupos de processos, estados)
                                                             └─ commands/   (builtins)
```

| Arquivo | Responsabilidade |
|---|---|
| [`minishell/lexer.py`](minishell/lexer.py) | texto → tokens; resolve aspas, `$...`, heredocs, pede mais linhas quando a entrada está incompleta |
| [`minishell/parser.py`](minishell/parser.py) | descendente recursivo; gramática no topo do arquivo; expande aliases |
| [`minishell/nodes.py`](minishell/nodes.py) | classes da AST |
| [`minishell/expand.py`](minishell/expand.py) | expansões na ordem do POSIX; aritmética segura via `ast` (sem `eval`) |
| [`minishell/shell.py`](minishell/shell.py) | executor: pipelines, redirecionamentos, controle de jobs, `$(...)` |
| [`minishell/syscalls.py`](minishell/syscalls.py) | wrappers das syscalls + trace |
| [`minishell/jobs.py`](minishell/jobs.py) | `Job`, `Process`, `JobTable` e tradução do status do `wait` |
| [`minishell/commands/`](minishell/commands) | builtins: `core`, `jobctl`, `ostools`, `pytools` e `nossos` (comandos do grupo) |
| [`minishell/explain.py`](minishell/explain.py) | desenho da AST e do plano de syscalls |
| [`minishell/repl.py`](minishell/repl.py), [`prompt.py`](minishell/prompt.py), [`history.py`](minishell/history.py) | laço interativo, readline, completação, prompt e histórico |

### Como um pipeline é executado

Para `a | b | c` o shell faz, na ordem (é exatamente o que `explain` e `trace` mostram):

1. `pipe()` → p1; `fork()` → filho 1: `setpgid(0,0)`, `tcsetpgrp`, `dup2(p1[w], 1)`, `execve(a)`
2. pai: `setpgid(filho1, filho1)`, `close(p1[w])`
3. `pipe()` → p2; `fork()` → filho 2: `setpgid(0, pgid)`, `dup2(p1[r], 0)`, `dup2(p2[w], 1)`, `execve(b)`
4. pai: `close(p1[r])`, `close(p2[w])`; e assim por diante
5. pai: `tcsetpgrp(0, pgid)`, `wait4(-1, WUNTRACED)` até todos terminarem ou pararem, `tcsetpgrp(0, shell)`

### Armadilhas de SO que o código resolve (e comenta)

- **Fechar as pontas do pipe no pai.** Se o pai mantiver a ponta de escrita aberta, o leitor nunca recebe EOF e o pipeline trava.
- **`setpgid` no pai *e* no filho.** Quem executar primeiro vence a corrida; assim o grupo sempre existe antes do `tcsetpgrp`.
- **`tcsetpgrp` no filho antes de restaurar os sinais.** Um processo em segundo plano que chama `tcsetpgrp` recebe SIGTTOU; por isso ele ainda está ignorado nesse momento.
- **Restaurar SIGPIPE nos filhos.** O Python ignora SIGPIPE, e sinais *ignorados* sobrevivem ao `execve`. Sem o reset, em `yes | head` o `yes` não morreria.
- **Builtins no próprio processo.** `cd` num filho mudaria o diretório do filho. Por isso builtins sozinhos rodam no shell, com os fds salvos por `fcntl(F_DUPFD_CLOEXEC)` e restaurados depois. Dentro de pipeline rodam num filho (fork sem exec).
- **Heredoc num arquivo já apagado.** `mkstemp` + `unlink` + `lseek(0)`: o fd continua válido e o arquivo some sozinho. Com um pipe, textos maiores que o buffer do kernel travariam o shell.
- **`wait4` em vez de `waitpid`.** Além do status, devolve o `rusage` de cada filho, que alimenta o `time`.
- **`WUNTRACED`/`WCONTINUED`.** Sem eles o shell não percebe que um job foi parado (Ctrl+Z) ou continuado.
- **`$$` é o PID do shell principal**, mesmo dentro de subshells, como no bash.

---

## Roteiro para apresentação

```bash
./msh exemplos/demo.msh           # demonstração não interativa de quase tudo
```

No modo interativo:

```bash
explain 'cat < /etc/passwd | sort | head -3 > saida.txt &'
trace on
ls | wc -l
trace off
sleep 100            # depois Ctrl+Z
jobs -l
ptree                # o sleep aparece "parado", com seu próprio PGID
bg; fg               # Ctrl+C para matar
lsfd | cat
time find / -name '*.conf' 2>/dev/null | wc -l
(ulimit -t 1; py 'while 1: pass')     # morto pelo kernel com SIGXCPU
seq 10 | pymap 'int(x) ** 2' | py 'sum(map(int, lines))'
stats
quemsou; quemsou | cat   # o PID muda: no pipeline o builtin roda num filho
zumbi 20 &               # depois rode ptree: o filho aparece como "zumbi"
orfao                    # o neto é adotado pelo init/launchd
pipecap                  # tamanho do buffer de um pipe
```

---

## Limitações conhecidas

- Não há estruturas de controle (`if`, `while`, `for`, `case`) nem funções: o foco é o modelo de processos.
- Não há `trap` nem `{ ...; }` (agrupamento sem subshell).
- Aliases definidos numa linha só valem a partir da linha seguinte (igual ao bash).
- No macOS o readline é o libedit, que não aceita cor na linha de digitação; a linha de cima do prompt é colorida.
- Não roda no Python nativo do Windows (cmd/PowerShell), só pelo WSL: o Windows não tem `fork()`, `termios`, grupos de processos nem sinais como SIGTSTP.
- No Linux, o RSS máximo mostrado pelo `time` inclui o filho Python antes do `execve` (o kernel preserva o pico através do exec).
