"""Capa 3 · Juego a una mano: acciones, perfiles y motor. Nada de aquí depende de Windows ni de Qt."""
from .actions import Action, valid_chord
from .engine import Engine, KeyOut, MoveOut
from .profile import Profile, ProfileStore
from .templates import TEMPLATES, build

__all__ = ["Action", "Engine", "KeyOut", "MoveOut", "Profile", "ProfileStore", "TEMPLATES", "build", "valid_chord"]
