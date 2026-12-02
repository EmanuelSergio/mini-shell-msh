"""Exceções usadas pelo shell."""


class ShellError(Exception):
    """Erro "normal" do shell: é mostrado ao usuário como mensagem, sem traceback."""


class ShellSyntaxError(ShellError):
    """Erro de sintaxe no comando digitado."""


class IncompleteInput(ShellSyntaxError):
    """A entrada terminou no meio de uma construção (aspas abertas, `|` no fim, heredoc...).

    O REPL captura esta exceção e pede mais uma linha com o prompt secundário.
    """


class ExpansionError(ShellError):
    """Falha ao expandir uma palavra (ex.: ${VAR:?msg}, divisão por zero em $((...)))."""


class RedirectError(ShellError):
    """Falha ao aplicar um redirecionamento (arquivo inexistente, fd inválido...)."""


class BuiltinError(ShellError):
    """Erro de um comando interno; `code` vira o status de saída ($?)."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class ShellExit(Exception):
    """Pedido para encerrar o shell (ou o subshell atual) com um código de saída."""

    def __init__(self, code=0):
        super().__init__(code)
        self.code = code
