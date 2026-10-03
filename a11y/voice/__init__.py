"""Lectura en voz alta de las traducciones (opcional)."""
from .narrator import Narrator, choose_gender
from .speakers import SpeakerBook
from .tts import Voice, create_engine, pick_defaults, voices_for

__all__ = ["Narrator", "SpeakerBook", "Voice", "choose_gender", "create_engine", "pick_defaults", "voices_for"]
