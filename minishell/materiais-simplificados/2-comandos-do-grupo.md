# Os quatro comandos do grupo

O código fica em `minishell/commands/nossos.py`. No msh, `help` mostra os quatro na seção **Comandos do grupo**.

| Comando | O que observar |
|---|---|
| `quemsou` | Mostra PID, PID do pai (PPID), grupo (PGID), sessão (SID), usuário e terminal. Compare com `quemsou \| cat`. No pipeline, a função roda num filho e o PID muda. |
| `zumbi [segundos]` | O filho termina com código 7 e aparece no estado `Z`. Quando o pai lê o resultado com `wait4()`, a entrada do filho sai da tabela de processos. |
| `orfao` | O shell cria um filho, que cria um neto. O filho termina primeiro. O neto continua vivo e mostra a troca do PPID quando o kernel o atribui a outro processo. |
| `pipecap` | Escreve num pipe sem leitor consumindo os dados. Com `O_NONBLOCK`, a escrita retorna `EAGAIN` quando o pipe está cheio. A capacidade medida foi 64 KiB no Mac usado no teste. |

Em `zumbi`, **o filho já terminou**. Em `orfao`, **o filho continua vivo depois que o pai termina**. O processo que adota o órfão depende do ambiente. No Mac do teste foi o `launchd` (PID 1).

Para ver o estado `Z` por mais tempo, rode `zumbi 20 &` e depois `ptree`. Para acompanhar as escritas no pipe, rode `trace pipecap`.

## Verificação no ambiente da apresentação

O material original registra 62 testes passando no macOS. No WSL/Ubuntu, rode a suíte a partir da pasta `mini-shell` e experimente os quatro comandos. A capacidade do pipe e o processo que adota o órfão podem variar.

```sh
python3 -m unittest discover -s tests
./msh
```
