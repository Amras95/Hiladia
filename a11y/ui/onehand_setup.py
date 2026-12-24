"""«Sin esfuerzo»: qué le resulta cómodo a la persona (una vez) y qué teclas usa cada juego."""
from __future__ import annotations

import copy
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..onehand import Profile, person as store
from ..onehand.actions import TURNS, order_chord, valid_chord
from ..onehand.person import MAX_KEYS, Person, timing, usable
from ..platform.input_remap import key_label
from .onehand_dialogs import CaptureDialog, chord_label, event_key

TAPS = 3
_QUESTIONS = {1: ("¿Puedes mantener una tecla pulsada?", ("No", "Un poco", "Sí")),
              2: ("¿Usas el ratón mientras juegas?", ("No", "Solo un poco", "Sí"))}


class PersonWizard(QDialog):
    """Sin pruebas ni puntuaciones. Se puede acabar tras la primera tecla."""

    def __init__(self, parent: QWidget | None = None, folder: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Sobre ti")
        self.setMinimumSize(640, 380)
        self.folder, self.forgotten = folder, False
        self.keys: list[str] = []
        self.replies: list[str] = []
        self.taps: list[tuple[float, float]] = []
        self.person: Person | None = None
        self.step, self._last, self._since = 0, 0.0, 0.0
        v = QVBoxLayout(self)
        self.big, self.info = QLabel(), QLabel()
        self.big.setProperty("role", "title")
        for w in (self.big, self.info):
            w.setWordWrap(True)
            w.setAlignment(Qt.AlignCenter)
            v.addWidget(w, 1 if w is self.big else 0)
        row = QHBoxLayout()
        self.answers: dict[str, QPushButton] = {}
        for code in store.ANSWERS:
            self.answers[code] = self._button("", lambda _=False, c=code: self._answer(c), row)
            self.answers[code].setMinimumHeight(64)
        v.addLayout(row)
        row = QHBoxLayout()
        self.forget_btn = self._button("Borrar mis datos", self.forget, row)
        self.forget_btn.setVisible(folder is not None and store.load(folder) is not None)
        self._button("Empezar de nuevo", self.restart, row)
        self._button("Cancelar", self.reject, row)
        self.next_btn = self._button("", self._next, row)
        self.next_btn.setProperty("role", "primary")
        v.addLayout(row)
        self._show()

    @staticmethod
    def _button(text: str, slot, row: QHBoxLayout) -> QPushButton:
        b = QPushButton(text)
        b.setFocusPolicy(Qt.NoFocus)                         # que Espacio e Intro se puedan elegir
        b.clicked.connect(slot)
        row.addWidget(b)
        return b

    def _show(self) -> None:
        asking = self.step in _QUESTIONS
        for i, b in enumerate(self.answers.values()):
            b.setVisible(asking)
            if asking:
                b.setText(_QUESTIONS[self.step][1][i])
        self.next_btn.setVisible(not asking)
        if asking:
            self.big.setText(_QUESTIONS[self.step][0])
            self.info.setText("Piensa en lo que te resulta cómodo, no en lo que podrías hacer con esfuerzo.")
        elif self.step == 0:
            self.big.setText("Apoya la mano donde descanse y pulsa las teclas que te salgan cómodas, de la mejor a la peor.")
            self.info.setText("Con una ya se puede. " + (f"Elegidas: {', '.join(key_label(k) for k in self.keys)}" if self.keys
                              else f"Puedes elegir hasta {MAX_KEYS} y parar cuando quieras."))
            self.next_btn.setText("Ya están")
            self.next_btn.setEnabled(bool(self.keys))
        else:
            self.big.setText(f"Toca {TAPS} veces «{key_label(self.keys[0])}», sin prisa.")
            self.info.setText(f"Sirve para no hacer caso a los roces. Toques: {len(self.taps)} de {TAPS}")
            self.next_btn.setText("Saltar")

    def restart(self) -> None:
        self.keys, self.replies, self.taps, self.step = [], [], [], 0
        self._show()

    def forget(self) -> None:
        store.delete(self.folder)
        self.forgotten = True
        self.forget_btn.hide()
        self.restart()
        self.info.setText("Borrado. Los juegos que ya tenías preparados siguen igual.")

    def _answer(self, code: str) -> None:
        self.replies.append(code)
        self.step += 1
        self._show()

    def _next(self) -> None:
        if self.step == 0:
            self.step = 1
            self._show()
        else:
            self.taps = []
            self._finish()

    def _finish(self) -> None:
        self.person = Person(self.keys, *self.replies, *timing(self.taps))
        self.accept()

    def keyPressEvent(self, e):
        k, now = event_key(e), time.monotonic()
        if e.isAutoRepeat() or not k:
            return
        if self.step == 0 and now - self._last >= 0.3 and k not in self.keys:    # antes, es un temblor
            if not usable(k):
                self.info.setText(f"«{key_label(k)}» está reservada. Elige otra.")
                return
            self.keys.append(k)
            self.step = 1 if len(self.keys) == MAX_KEYS else 0
            self._show()
        elif self.step == 3 and k == self.keys[0]:
            self._since = now

    def keyReleaseEvent(self, e):
        k, now = event_key(e), time.monotonic()
        if e.isAutoRepeat():
            return
        self._last = now
        if self.step == 3 and self._since and k == self.keys[0]:
            self.taps.append((self._since, now))
            self._since = 0.0
            self._show()
            if len(self.taps) == TAPS:
                self._finish()


class GameKeys(CaptureDialog):
    """Pide una a una las teclas que usa el juego. Lo puede rellenar otra persona."""

    def __init__(self, profile: Profile, parent: QWidget | None = None):
        super().__init__("", True, parent)
        self.setWindowTitle("Teclas del juego")
        self.p = copy.deepcopy(profile)
        wanted: list[str] = []
        for a in [*(acts[0] for acts in self.p.bindings.values()), *self.p.list_items, *self.p.absent]:
            if a in TURNS:
                wanted += [f"game_{a}"] if self.p.turn_method == "keys" else []
            else:
                wanted.append("move_forward" if a == "advance" else a)
        if not self.p.fixed_camera:
            wanted += ["move_left", "move_right"]            # hacen de flechas en el modo menú
        self.todo = [a for a in dict.fromkeys(wanted) if a in self.p.actions]
        self.at = 0
        self.text = self.findChild(QLabel)
        row = QHBoxLayout()
        self.back_btn, self.absent_btn, self.skip_btn, self.finish_btn = (
            QPushButton(t) for t in ("Anterior", "El juego no la tiene", "Dejarla como está", "Terminar"))
        for b, slot in ((self.back_btn, lambda: self._go(-1)), (self.absent_btn, self._absent),
                        (self.skip_btn, lambda: self._go(1)),
                        (self.finish_btn, self.accept)):
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            row.addWidget(b)
        self.layout().insertLayout(1, row)
        self._show()

    def _show(self) -> None:
        a = self.p.actions[self.todo[self.at]]
        self.text.setText(f"{self.at + 1} de {len(self.todo)}\n\nPulsa la tecla que usa el juego para:\n«{a.name}»\n\n"
                          f"Ahora: {'marcada como que no la tiene' if self.todo[self.at] in self.p.absent else chord_label(a.chord)}")
        self.back_btn.setEnabled(self.at > 0)

    def _go(self, step: int) -> None:
        self._mods = []
        if self.at + step >= len(self.todo):
            self.accept()
            return
        self.at = max(0, self.at + step)
        self._show()

    def _absent(self) -> None:
        if self.todo[self.at] not in self.p.absent:
            self.p.absent.append(self.todo[self.at])
        self._go(1)

    def _done(self, k: str) -> None:
        keys = order_chord([*self._mods, k])
        if valid_chord(keys):
            self.p.actions[self.todo[self.at]].chord = keys
            self.p.absent = [a for a in self.p.absent if a != self.todo[self.at]]
            self._go(1)
