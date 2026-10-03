from .cache import TranslationCache
from .engines import TRANSLATORS, Translator, TranslationError, create_translator, missing_key
from .service import TranslationService

LANGUAGES: list[tuple[str, str]] = [
    ("auto", "Detectar automáticamente"),
    ("en", "Inglés"),
    ("ja", "Japonés"),
    ("zh-CN", "Chino simplificado"),
    ("zh-TW", "Chino tradicional"),
    ("ko", "Coreano"),
    ("es", "Español"),
    ("fr", "Francés"),
    ("de", "Alemán"),
    ("it", "Italiano"),
    ("pt", "Portugués"),
    ("ru", "Ruso"),
    ("pl", "Polaco"),
    ("ca", "Catalán"),
    ("gl", "Gallego"),
    ("eu", "Euskera"),
]

__all__ = ["LANGUAGES", "TRANSLATORS", "TranslationCache", "TranslationError", "TranslationService",
           "Translator", "create_translator", "missing_key"]
