"""Cores ANSI para o terminal.

Só são usadas quando o descritor de destino é um terminal (os.isatty), então
`jobs | cat` ou `help > arquivo` saem sem códigos de escape. NO_COLOR desliga tudo.
"""
import os

ENABLED = 'NO_COLOR' not in os.environ and os.environ.get('TERM') != 'dumb'

_CODES = {
    'reset': '0', 'bold': '1', 'dim': '2', 'italic': '3', 'underline': '4',
    'red': '31', 'green': '32', 'yellow': '33', 'blue': '34',
    'magenta': '35', 'cyan': '36', 'white': '37', 'gray': '90',
    'bred': '91', 'bgreen': '92', 'byellow': '93', 'bblue': '94',
    'bmagenta': '95', 'bcyan': '96',
}


def isatty(fd):
    try:
        return os.isatty(fd)
    except OSError:
        return False


def paint(text, *styles):
    """Envolve `text` com os códigos ANSI dos estilos pedidos."""
    if not ENABLED or not styles:
        return str(text)
    seq = ';'.join(_CODES[s] for s in styles)
    return f'\033[{seq}m{text}\033[0m'


def painter(fd):
    """Devolve uma função paint() que só colore se `fd` for um terminal."""
    if ENABLED and isatty(fd):
        return paint
    return lambda text, *styles: str(text)
