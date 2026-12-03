# Roteiro para apresentação

[← voltar ao README](../README.md)

Esta página é a lista rápida de comandos. Para a versão cronometrada, com falas e o que apontar em cada saída, veja o [roteiro de 15 minutos](estudo/3-roteiro-de-apresentacao.md).

## Demonstração automática

```bash
./msh exemplos/demo.msh < /dev/null    # demonstração não interativa de quase tudo
```

O `< /dev/null` evita que a linha `py 'while 1: pass'` fique esperando a entrada padrão.

## No modo interativo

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
```

## Comandos do grupo

```bash
quemsou; quemsou | cat   # o PID muda: no pipeline o builtin roda num filho
zumbi 20 &               # depois rode ptree: o filho aparece como "zumbi"
orfao                    # o neto é adotado pelo init/launchd
pipecap                  # tamanho do buffer de um pipe
```
