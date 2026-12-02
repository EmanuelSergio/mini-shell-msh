# Roteiro de apresentação do msh

## Preparação

No Ubuntu do WSL, abra um terminal na pasta `mini-shell`. Rode `python3 -m unittest discover -s tests`, confira `command -v ps` e abra o shell com `./msh`. Se o arquivo estiver sem permissão de execução, use `python3 msh`.

## Demonstração de cerca de 15 minutos

### 1. Apresente o shell (2 min)

> O msh é um shell em Python. Ele lê o que a gente digita, interpreta o comando e pede ao sistema operacional que execute o trabalho.

Rode `echo $$` para mostrar o PID do shell. Compare `type cd` com `type mkdir`. O `cd` é uma função interna porque precisa mudar o diretório do próprio shell. O `mkdir` é um programa que o shell encontra no `PATH`.

### 2. Mostre como um programa roda (3 min)

Rode `trace 'ls -d .'` e aponte as três chamadas principais.

- `fork()` cria o filho.
- `execve()` carrega o `ls` no filho, mantendo seu PID.
- `wait4()` permite ao shell esperar e obter o resultado.

Mostre `launch_job()` e `exec_external()` em `shell.py`. As chamadas passam por `syscalls.py`, que usa o módulo `os` e imprime o trace.

### 3. Mostre pipes, arquivos e jobs (4 min)

| Faça no msh | Explique enquanto mostra |
|---|---|
| `explain 'ls \| wc -l'` e depois `ls \| wc -l` | O plano mostra dois filhos e um pipe. `dup2()` liga a saída do `ls` à entrada do `wc`, que conta as linhas. |
| `lsfd` e depois `lsfd \| cat` | O descritor 1 aponta para o terminal no primeiro caso e para o pipe no segundo. |
| `ls > lista.txt` e depois `cat lista.txt` | O shell abre o arquivo e liga o descritor 1 a ele antes de executar o `ls`. Use um nome de arquivo disponível, pois `>` substitui o conteúdo. |
| `sleep 60`, Ctrl+Z, `jobs`, `fg`, Ctrl+C | Ctrl+Z pausa o job. `fg` retoma o job e entrega o terminal ao grupo dele. Ctrl+C envia o sinal de interrupção a esse grupo. |

### 4. Apresente os comandos do grupo (5 min)

| Digite | Aponte na saída |
|---|---|
| `quemsou` e `quemsou \| cat` | O PID muda e o PPID do filho passa a ser o PID do msh. |
| `zumbi` | Mostre o estado `Z` e a linha em que `wait4()` recolhe o código 7. |
| `orfao` | Mostre o PPID do neto antes e depois de o pai terminar. |
| `pipecap` | Leia a capacidade que apareceu. `EAGAIN` indica que a escrita sem bloqueio encontrou o pipe cheio. |

Se pedirem o código, abra `minishell/commands/nossos.py` e mostre o registro com `@builtin`, o `fork()` e o `wait4()` de `zumbi`.

### 5. Encerre (1 min)

> O msh mostra na prática como um shell cria processos, conecta a entrada e a saída dos programas e controla quem usa o terminal. Os quatro comandos do grupo demonstram esses conceitos separadamente.

## Perguntas para ensaiar

- **Por que o wc sabe quando parar?** A leitura sinaliza fim da entrada quando todos os descritores da ponta de escrita do pipe fecham.
- **O que o `dup2()` faz?** Faz um número, como o 1 da saída padrão, apontar para o mesmo arquivo ou pipe de outro descritor.
- **Quem adota o órfão?** O kernel atribui o processo a outro responsável, que pode ser o PID 1 ou um subreaper, conforme o ambiente.
- **Por que aparece 130 após Ctrl+C?** É 128 mais o número do sinal `SIGINT`, que é 2.
- **Qual a diferença entre `explain` e `trace`?** O primeiro exibe o plano. O segundo executa o comando e registra as chamadas instrumentadas.
