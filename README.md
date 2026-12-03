# msh

**Um mini shell POSIX em Python que fala direto com o kernel.**

![Python](https://img.shields.io/badge/python-3.8%2B-3776AB?logo=python&logoColor=white)
![Dependências](https://img.shields.io/badge/depend%C3%AAncias-nenhuma-brightgreen)
![Plataformas](https://img.shields.io/badge/plataformas-Linux%20%7C%20macOS%20%7C%20WSL-lightgrey)

O `msh` cria processos, pipes e redirecionamentos com as mesmas chamadas de sistema que um shell em C usaria (`fork`, `execve`, `pipe`, `dup2`, `wait4`, `setpgid`, `tcsetpgrp`, `kill`), **sem `subprocess` e sem `os.system`**. Um strace embutido mostra cada uma delas ao vivo:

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

## Destaques

- **Shell POSIX:** pipes, redirecionamentos, heredoc, `&&`/`||`, subshells, variáveis, `$(...)`, `$((...))`, glob e aliases.
- **Controle de jobs:** grupos de processos, Ctrl+C, Ctrl+Z, `jobs`, `fg`, `bg`, `kill`, `wait`.
- **Ferramentas de SO:** `trace` (syscalls ao vivo), `explain` (AST e plano de syscalls), `ptree`, `lsfd`, `time` com `rusage`.
- **Comandos do grupo:** `quemsou`, `zumbi`, `orfao` e `pipecap`, cada um demonstrando um conceito de processos.
- **Python no pipeline:** `py`, `pymap` e `pyfilter` rodam expressões Python como estágios de um pipe.

## Como rodar

Requer Python 3.8+ em Linux, macOS ou Windows via WSL. Nenhuma dependência externa.

```bash
git clone https://github.com/EmanuelSergio/mini-shell-msh.git
cd mini-shell-msh
./msh
```

Outros modos (`-c`, scripts, Docker) e o passo a passo do WSL estão em [docs/instalacao.md](docs/instalacao.md).

## Experimente

```bash
explain 'ls | wc -l'     # mostra a AST e as syscalls, sem executar
trace on                 # liga o strace embutido
sleep 100                # depois Ctrl+Z, jobs, fg
quemsou | cat            # o PID muda: no pipeline o builtin roda num filho
help                     # lista todos os comandos
```

## Estrutura do projeto

```
mini-shell-msh/
├── msh                  executável (./msh)
├── minishell/           código-fonte
│   ├── main.py          ponto de entrada: interativo, -c, script ou stdin
│   ├── repl.py          laço interativo, prompt, histórico e Tab
│   ├── lexer.py         texto → tokens
│   ├── parser.py        tokens → árvore sintática (AST)
│   ├── shell.py         executor: fork, pipe, dup2, wait4, jobs
│   ├── expand.py        $VAR, $(...), $((...)), glob, chaves
│   ├── syscalls.py      wrappers das syscalls + trace
│   └── commands/        comandos internos (nossos.py = comandos do grupo)
├── tests/               62 testes automáticos
├── exemplos/            demo.msh e um modelo de ~/.mshrc
├── docs/                documentação detalhada e guias de estudo
└── Dockerfile
```

## Testes

```bash
python3 -m unittest discover -s tests -v
```

## Documentação

| Documento | Conteúdo |
|---|---|
| [Instalação e execução](docs/instalacao.md) | Linux, macOS, WSL, Docker e modos de uso |
| [Funcionalidades](docs/funcionalidades.md) | Tudo o que o shell faz, com exemplos |
| [Arquitetura](docs/arquitetura.md) | Módulos, execução de um pipeline, mapa de syscalls e limitações |
| [Roteiro de apresentação](docs/apresentacao.md) | Sequência de comandos para demonstrar o projeto |

**Guias de estudo**, em linguagem simples: [como o shell funciona](docs/estudo/1-explicacao-do-shell.md) · [os comandos do grupo](docs/estudo/2-comandos-do-grupo.md) · [roteiro de 15 minutos com falas](docs/estudo/3-roteiro-de-apresentacao.md).

## Limitações

Não há `if`, `while`, `for`, `case` nem funções: o foco é o modelo de processos. No Windows, roda só pelo WSL. A lista completa está em [docs/arquitetura.md](docs/arquitetura.md#limitações-conhecidas).
