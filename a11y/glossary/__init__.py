from .extract import Candidate, extract_candidates
from .protect import Prepared, TermProtector
from .store import DEFAULT_GAME, Glossary, GlossaryView, Term

__all__ = ["Candidate", "DEFAULT_GAME", "Glossary", "GlossaryView", "Prepared", "Term", "TermProtector",
           "extract_candidates"]


def game_id_for(process: str, title: str) -> str:
    """Nombre de glosario a partir de la ventana: el ejecutable es más estable que el título."""
    if process:
        name = process.rsplit(".", 1)[0] if process.lower().endswith(".exe") else process
        return name
    return title.strip() or DEFAULT_GAME
