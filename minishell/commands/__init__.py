"""
Comandos internos (builtins).

Um builtin é uma função Python `fn(shell, argv) -> status`. Quando aparece sozinho
ele roda dentro do próprio processo do shell (obrigatório para cd, export, exit...);
dentro de um pipeline ele roda num filho criado por fork() — sem execve.
"""

BUILTINS = {}   # nome -> função
HELP = {}       # nome -> (uso, descrição, categoria, apelidos)

CATEGORIES = (
    'Básicos',
    'Variáveis e aliases',
    'Processos e jobs',
    'Sistema operacional',
    'Superpoderes Python',
    'Comandos do grupo',
)


def builtin(name, usage, desc, category='Básicos', aliases=()):
    def register(fn):
        BUILTINS[name] = fn
        for alias in aliases:
            BUILTINS[alias] = fn
        HELP[name] = (usage, desc, category, tuple(aliases))
        return fn
    return register


from . import core, jobctl, ostools, pytools  # noqa: E402,F401  (registram os comandos)
from . import nossos  # noqa: E402,F401  (comandos criados pelo grupo)
