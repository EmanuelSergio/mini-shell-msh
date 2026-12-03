# Funcionalidades

[← voltar ao README](../README.md)

- [Shell POSIX básico](#shell-posix-básico)
- [Controle de jobs](#controle-de-jobs)
- [Ferramentas didáticas de SO](#ferramentas-didáticas-de-so)
- [Comandos criados pelo grupo](#comandos-criados-pelo-grupo)
- [Python dentro do pipeline](#python-dentro-do-pipeline)
- [Conveniências](#conveniências)

## Shell POSIX básico

- Comandos externos com busca no `PATH` e cache (`hash`)
- Pipes com N estágios: `cat f | sort | uniq -c | sort -rn | head`
- Redirecionamentos: `<`, `>`, `>>`, `>|`, `2>`, `2>&1`, `&>`, `&>>`, `>&-` (fecha fd), `3>arq`
- Heredoc `<<EOF` (com e sem expansão: `<<'EOF'`) e here-string `<<<`
- Listas: `;`, `&&`, `||`, `!` (negação), subshell `( ... )`, segundo plano `&`
- Aspas simples, duplas, `\` e continuação de linha; comentários com `#`
- Variáveis e parâmetros: `$VAR`, `${VAR}`, `${VAR:-padrão}`, `${VAR:=x}`, `${VAR:+x}`, `${VAR:?erro}`, `${#VAR}`, `$?`, `$$`, `$!`, `$#`, `$0..$9`, `"$@"`, `$RANDOM`, `$SECONDS`, `$PIPESTATUS`
- `VAR=x cmd` (ambiente só para aquele comando), `export`, `unset`
- Substituição de comando `$(...)` e `` `...` `` (aninhável)
- Aritmética `$(( ))` com sintaxe do C (`&&`, `||`, `!`, `a ? b : c`) e ponto flutuante (`$((1.5*2))`)
- Glob `*`, `?`, `[abc]` e glob recursivo `**/*.py`; chaves `{a,b}`, `{1..10}`, `{01..05}`, `{a..e}`; til `~`, `~usuario`
- Aliases (com expansão recursiva segura), `source`, `exec`, `read`, `set -x`, `set -e`, `set -o pipefail`

## Controle de jobs

- Cada pipeline roda num **grupo de processos** próprio; o terminal é entregue a ele com `tcsetpgrp`
- **Ctrl+C** mata só o job em primeiro plano; o shell sobrevive
- **Ctrl+Z** para o job; `jobs`, `fg %n`, `bg %n`, `kill %n`, `wait`
- Job em segundo plano que tenta ler do terminal é parado com SIGTTIN (e o shell avisa)
- O modo do terminal de cada job é salvo e restaurado (dá para suspender o `vim` ou o REPL do Python)
- Avisos antes do prompt: `[1]+  Concluído   sleep 5`, `Morto (SIGTERM)`, `Saída 2`
- Mensagens de morte por sinal: `Segmentation fault: 11`, `Terminated: 15`, status `128+N`
- `exit` avisa quando há jobs parados; ao sair, jobs parados recebem SIGHUP + SIGCONT

## Ferramentas didáticas de SO

| Comando | O que mostra |
|---|---|
| `trace on` / `trace off` / `trace 'cmd'` | cada syscall do shell e dos filhos, ao vivo, estilo strace |
| `explain 'cmd'` | a AST do comando e o **plano** de syscalls (pipes, forks, dup2, execve), sem executar |
| `ptree` | árvore de processos a partir do shell com PID, **PGID**, estado (rodando/parado/zumbi) e qual grupo está em primeiro plano |
| `lsfd` | descritores abertos: tente `lsfd`, `lsfd \| cat` (fd 1 vira pipe) e `lsfd 3>/dev/null` |
| `time pipeline` | tempo real/usuário/kernel + memória máxima, trocas de contexto e page faults (via `wait4`) |
| `ulimit`, `umask`, `hash` | limites de recursos, máscara de permissões, cache do `PATH` |

## Comandos criados pelo grupo

Ficam em [`minishell/commands/nossos.py`](../minishell/commands/nossos.py) e aparecem no `help` na seção **Comandos do grupo**. Cada um demonstra um conceito de processos:

| Comando | O que demonstra | Syscalls envolvidas |
|---|---|---|
| `quemsou` | PID, PPID, PGID, sessão, usuário e terminal do processo. Compare `quemsou` com `quemsou \| cat`: no pipeline o PID muda, porque o builtin roda num filho criado por `fork()` | `getpid`, `getppid`, `getpgrp`, `getsid`, `tcgetpgrp` |
| `zumbi [segundos]` | o filho termina com `_exit(7)` e fica no estado **Z** até o pai chamar `wait4()`. Com `zumbi 20 &` e depois `ptree`, o zumbi aparece na árvore | `fork`, `_exit`, `wait4` |
| `orfao` | o filho cria um neto e termina; o neto vê o PPID mudar para o processo que o **adotou** (init/launchd ou um subreaper) | `fork`, `pipe`, `write`, `getppid`, `wait4` |
| `pipecap` | mede quantos bytes cabem no buffer de um pipe: escreve com `O_NONBLOCK` até o kernel responder **EAGAIN** (64 KiB no Linux e no macOS) | `pipe`, `fcntl(F_SETFL, O_NONBLOCK)`, `write` |

Com `trace on` (ou `trace orfao`) dá para ver cada `fork`, `write` e `wait4` desses comandos.

## Python dentro do pipeline

Dentro de um pipeline, estes comandos rodam num filho criado por `fork()` **sem `execve()`**: o filho é uma cópia do interpretador, lendo do pipe e escrevendo no próximo.

```bash
seq 100 | py 'sum(map(int, lines))'                         # 5050
py '2 ** 100'                                               # inteiros de precisão arbitrária
ls -l | pyfilter 'int(f[4]) > 1000' | pymap 'f[-1], f[4]'   # f = campos da linha
cat log.txt | pymap 'x.upper()' | sort | uniq -c
curl -s https://api.github.com/users/octocat | py 'json.loads(text)["name"]'
py 'Counter(sh("ls").split(".")).most_common(3)'            # sh() roda um comando do msh
```

## Conveniências

- Prompt em duas linhas com diretório (abreviado estilo fish), **branch do git** (lido de `.git/HEAD`, sem rodar o git), jobs ativos, tempo do último comando e status de erro
- **Tab** completa comandos, arquivos, `$VARIÁVEIS` e `%jobs`; depois de `cd`, só diretórios
- Histórico persistente em `~/.msh_history` com status e duração de cada comando; `!!`, `!n`, `!-n`, `!prefixo`, `!$`; comandos iniciados com espaço não são gravados
- `stats`: comandos mais usados, que mais falharam, mais lentos e atividade por hora
- **"Você quis dizer...?"** para comandos não encontrados (distância de Damerau-Levenshtein: `sl` → `ls`, `gti` → `git`)
- **auto-cd**: digitar só o nome de um diretório entra nele (`..` sobe um nível)
- Entrada multilinha: aspas abertas, `|` ou `&&` no fim da linha e heredoc pedem continuação (`…`)
- `~/.mshrc` é lido na inicialização (veja [`exemplos/mshrc`](../exemplos/mshrc))
