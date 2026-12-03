# Instalação e execução

[← voltar ao README](../README.md)

## Requisitos

- Python 3.8 ou mais novo, em Linux, macOS ou Windows via WSL.
- Nenhuma dependência externa: só a biblioteca padrão.

Testado no macOS (Python 3.9) e no Ubuntu 24.04 (Python 3.12) e 22.04 (Python 3.10).

## Linux e macOS

```bash
git clone https://github.com/EmanuelSergio/mini-shell-msh.git
cd mini-shell-msh
./msh
```

## Modos de uso

```bash
./msh                       # modo interativo
./msh -c 'ls | wc -l'       # executa um comando e sai
./msh exemplos/demo.msh     # executa um script ($0, $1, $@ funcionam)
echo 'echo oi' | ./msh      # lê comandos da entrada padrão
./msh --trace               # já começa com o trace de syscalls ligado
./msh --no-rc --no-banner   # sem ~/.mshrc e sem a mensagem de boas-vindas
```

O arquivo [`exemplos/mshrc`](../exemplos/mshrc) é um modelo de `~/.mshrc`, lido toda vez que o shell abre no modo interativo.

## Windows (WSL)

O msh é um shell POSIX: usa `fork`, grupos de processos e sinais do Unix, que não existem no Windows. No Windows ele roda dentro do **WSL** (Windows Subsystem for Linux), que é um Linux de verdade. O comportamento é o mesmo do Ubuntu.

1. No PowerShell **como administrador**, rode `wsl --install` e reinicie o computador. Isso instala o WSL 2 com Ubuntu, que já vem com o Python 3.
2. Abra o **Ubuntu** pelo menu Iniciar (de preferência no Windows Terminal, que mostra cores e símbolos) e crie o usuário.
3. Dentro do Ubuntu, coloque o projeto **no sistema de arquivos do Linux** (em `~`, não em `/mnt/c/...`):

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/EmanuelSergio/mini-shell-msh.git ~/mini-shell-msh
cd ~/mini-shell-msh
./msh
```

Também dá para abrir direto do PowerShell ou do cmd, na pasta do projeto: `wsl python3 msh`.

## Docker

```bash
docker build -t msh .
docker run -it --rm msh
```

A imagem usa `python:3.12-slim` e instala `procps` (para o `ps`, usado por `ptree`, `zumbi` e `orfao`). O `-it` é necessário porque o shell é interativo.

## Problema comum: `python3\r`

Se aparecer `/usr/bin/env: 'python3\r': No such file or directory`, os arquivos foram salvos com fim de linha do Windows (CRLF). Converta com:

```bash
sed -i 's/\r$//' msh
```

O `.gitattributes` do projeto evita isso quando o clone é feito pelo git. Scripts `.msh` com CRLF funcionam normalmente.

## Testes

```bash
python3 -m unittest discover -s tests -v
```

São 62 testes: lexer, parser, expansões, pipes, redirecionamentos, jobs, comandos do grupo e o modo interativo num terminal falso (`pty`).
