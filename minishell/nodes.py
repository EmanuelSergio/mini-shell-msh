"""
Nós da árvore sintática (AST) produzida pelo parser.

Exemplo:  cat < in.txt | sort && echo ok &

    CommandList
    └── ListItem (background=True)
        └── AndOr
            ├── Pipeline [SimpleCommand(cat, redir <), SimpleCommand(sort)]
            └── && Pipeline [SimpleCommand(echo ok)]
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .lexer import HereDoc, Word


@dataclass
class Redirect:
    fd: Optional[int]           # None = descritor padrão do operador (0 para <, 1 para >)
    op: str                     # <  >  >>  <<  <<<  &>  &>>  >&  <&  >|
    target: Word
    heredoc: Optional[HereDoc] = None


@dataclass
class Assignment:
    name: str
    value: Word


@dataclass
class SimpleCommand:
    assigns: List[Assignment]
    words: List[Word]
    redirects: List[Redirect]
    text: str = ''


@dataclass
class Subshell:
    body: 'CommandList'
    redirects: List[Redirect] = field(default_factory=list)
    text: str = ''


@dataclass
class Pipeline:
    commands: list              # SimpleCommand | Subshell
    negate: bool = False        # ! cmd
    timed: bool = False         # time cmd
    text: str = ''


@dataclass
class AndOr:
    first: Pipeline
    rest: List[Tuple[str, Pipeline]] = field(default_factory=list)   # [('&&', p), ('||', p)]
    text: str = ''


@dataclass
class ListItem:
    node: AndOr
    background: bool = False


@dataclass
class CommandList:
    items: List[ListItem] = field(default_factory=list)
