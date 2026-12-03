# Como funciona o mini shell (msh)

O msh lê comandos no terminal e os executa. Ao digitar `ls`, o shell encontra o programa no `PATH` e pede ao kernel, o núcleo do sistema operacional, que o execute.

## Do texto à execução

1. `repl.py` mostra o prompt e lê o comando.
2. `lexer.py` separa palavras e operadores, como `ls` e `|`.
3. `parser.py` organiza essas partes numa árvore sintática (AST).
4. `shell.py` percorre a árvore, usa `expand.py` para resolver expressões como `$HOME` e `*.py` e executa os comandos.

Em `shell.py`, `launch_job()` chama `fork()` para criar um filho. No filho, `exec_external()` chama `execve()` para carregar o programa mantendo o mesmo PID. Para comandos em primeiro plano, `wait_foreground()` usa `wait4()` para acompanhar os filhos e obter seus resultados. O código de saída 0 indica sucesso.

As funções do executor chamam wrappers em `syscalls.py`, que repassam as operações ao módulo `os` e registram as chamadas quando o trace está ligado.

```sh
explain 'ls | wc -l'
trace 'ls | wc -l'
```

O primeiro comando mostra a árvore e o plano. O segundo executa o pipeline e mostra as chamadas registradas.

## Comandos internos

`cd` roda no próprio shell quando executado sozinho em primeiro plano. A chamada `chdir()` muda o diretório do processo que a executa. Por isso, o código de `cd` em `commands/core.py` altera a pasta do shell. Os comandos do grupo são funções Python registradas com `@builtin` em `commands/nossos.py`.

## Pipes e redirecionamento

Os descritores padrão são **0** (entrada), **1** (saída) e **2** (erros).

| Exemplo | O que acontece |
|---|---|
| `ls > lista.txt` | O filho abre o arquivo com `open()` e usa `dup2()` para fazer o descritor 1 apontar para ele. |
| `ls \| wc -l` | O shell cria um pipe. Um filho liga a saída do `ls` à ponta de escrita e outro liga a entrada do `wc` à ponta de leitura. O `wc -l` conta as linhas recebidas. |

No pipeline, todas as cópias da ponta de escrita precisam fechar para que o leitor receba o fim da entrada.

## Primeiro e segundo plano

No modo interativo, o msh agrupa os processos de um job com `setpgid()` e usa `tcsetpgrp()` para entregar o terminal ao grupo em primeiro plano. O Ctrl+C envia `SIGINT` a esse grupo e o Ctrl+Z envia `SIGTSTP`, que normalmente pausa o job. Use `jobs` para listar, `fg` para retomar em primeiro plano e `bg` para retomar em segundo plano. Com `sleep 30 &`, o prompt volta enquanto o comando continua.
