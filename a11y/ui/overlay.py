"""Overlays que se dibujan encima del juego.

- No reciben clics ni foco (WS_EX_TRANSPARENT + WS_EX_NOACTIVATE): el juego sigue
  recibiendo todo el ratón y el teclado.
- Se excluyen de la captura (WDA_EXCLUDEFROMCAPTURE): el OCR nunca se lee a sí
  mismo y tampoco aparecen en streams o grabaciones.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter, QPen, QTextLayout,
                           QTextOption)
from PySide6.QtWidgets import QWidget

from ..config import OverlayConfig
from ..layers.translation import StepResult, TranslatedItem
from ..platform import IS_WINDOWS, win32
from .common import ACCENT, physical_to_logical

log = logging.getLogger(__name__)

_FLAGS = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
          | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)


KEEP_ALIVE_SECONDS = 2.5  # máximo que una traducción sigue puesta mientras el texto de debajo está cambiando
FADE_IN = 0.08            # s: aparición suave de un parche nuevo
FADE_OUT = 0.08           # s: desaparición (rápida: el texto del juego ya no está)
LIVE_INTERVAL = 0.7       # s: mientras el juego escribe, la traducción provisional cambia como mucho a este ritmo
SETTLE = 0.15             # s: espera antes de poner la traducción completa de un texto que se estaba escribiendo
REVEAL_CPS = 90.0         # letras por segundo al "escribir" la traducción (más rápido si es larga)
REVEAL_MAX = 0.35         # s: tiempo máximo en escribir una traducción entera
GONE_BLOCK = 1.2          # s: tras desaparecer, no se vuelve a poner por una lectura antigua del OCR
PROVISIONAL_WAIT = 1.0   # s: con una traducción rápida provisional, se espera a la buena antes de ponerla
TRACK_TRUST = 0.35       # s: tras moverlo el rastreador, su posición vale más que la (atrasada) del OCR
MOVED_REACH = 6.0         # un texto que se desplaza hasta 6 alturas de línea sigue siendo el mismo
TRACKED_PERSIST = 0.45    # s: si el rastreador deja de verlo y el OCR tampoco lo lee, se quita
_KEY_MARK = re.compile(r"\[([A-Za-z0-9*]{1,2})\]")  # icono de tecla dentro de la frase ("[Q]")
_INLINE_MARK = re.compile(r"\[[A-Za-z0-9*]{1,2}\]|[{}]")   # iconos y principio/fin de palabras resaltadas


def _plain(text: str) -> str:
    """Sin las marcas de palabras resaltadas ({…})."""
    return text.replace("{", "").replace("}", "")
SMOOTH = [True]           # Ajustes → «Transiciones suaves» (lista para poder cambiarlo en caliente)
# La traducción sale de golpe (sin "escribirse" letra a letra ni enseñar la provisional mientras el juego escribe):
# ver el texto generarse o cambiar molesta a algunas personas
INSTANT = [True]
# Con "de golpe" la traducción se prepara sin enseñarla (la buena, su letra y su fondo) y se pone UNA vez, todo a la
# vez; mientras, se ve el texto original del juego y, en una esquina, «Traduciendo…».
HOLD_MAX = 8.0            # s: como mucho se espera a la traducción buena; después, la rápida (mejor que nada)
FONT_WAIT = 1.2           # s: como mucho se espera a saber la letra del juego para esa frase
HINT_AFTER = 0.4          # s: «Traduciendo…» solo si la espera dura algo (si no, parpadearía)
HINT_LINGER = 0.5         # s: y se quita un poco después de que deje de haber espera
HINT_FORGET = 6.0         # s: un texto que lleva tanto sin traducción ya no cuenta como "traduciéndose"


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    # no dejar una palabra a medias: se vuelve al último espacio
    return n if n == len(a) == len(b) else max(0, b.rfind(" ", 0, n) + 1)


@dataclass
class _Entry:
    item: TranslatedItem
    first_seen: float
    last_seen: float
    tracked_at: float = 0.0  # última vez que el rastreador lo movió
    confirmed: float = 0.0   # última vez que el OCR leyó exactamente este texto
    tracker_seen: float = 0.0  # última vez que el rastreador lo vio en su sitio
    shown: list | None = None  # posición dibujada ahora (se acerca suavemente a item.rect)
    vel: tuple = (0.0, 0.0)    # px/s, para adelantarse al movimiento entre lecturas del rastreador
    reveal_from: int = 0       # letras de la traducción ya visibles al empezar a "escribirla"
    reveal_start: float = 0.0
    text_changed: float = 0.0  # cuándo cambió por última vez el texto dibujado
    pending: TranslatedItem | None = None  # traducción que espera su momento (texto escribiéndose)
    pending_due: float = 0.0
    missed: int = 0            # lecturas seguidas del OCR en las que no apareció
    ready_at: float = 0.0      # "de golpe": cuándo se enseñó (0 = aún preparándose, no se ve)

    def __post_init__(self):
        self.confirmed = self.confirmed or self.last_seen
        self.reveal_start = self.reveal_start or self.first_seen
        self.text_changed = self.text_changed or self.first_seen
        if self.shown is None:
            self.shown = [float(v) for v in self.item.rect]

    def visible_chars(self, now: float) -> int:
        text = self.item.translation or ""
        cap = len(text)
        progress = getattr(self.item, "progress", None)
        if progress is not None:
            # frase ya vista que el juego está volviendo a escribir: su traducción avanza al mismo ritmo
            cap = min(len(text), max(1, int(round(len(text) * min(1.0, progress * 1.05)))))
            nxt = text.find(" ", cap)
            if 0 < cap < len(text) and text[cap - 1] != " " and nxt != -1:
                cap = nxt  # sin cortar una palabra por la mitad
        if not SMOOTH[0] or INSTANT[0]:
            return cap
        rest = len(text) - self.reveal_from
        if rest <= 0:
            return cap
        speed = max(REVEAL_CPS, rest / REVEAL_MAX)
        return min(cap, self.reveal_from + int((now - self.reveal_start) * speed))


class OverlayBase(QWidget):
    capture_excluded = Signal(bool)

    def __init__(self, cfg: OverlayConfig, persist_seconds: float):
        super().__init__(None, _FLAGS)
        self.cfg = cfg
        SMOOTH[0] = getattr(cfg, "smooth", True)
        INSTANT[0] = getattr(cfg, "instant_text", True)
        self.persist = persist_seconds
        self.excluded: bool | None = None
        self.entries: dict[str, _Entry] = {}
        self.target_hwnd = 0          # ventana del juego (para quitarle el "siempre encima")
        self.capture_visible = False  # True: se ve en Discord/OBS/capturas
        self._demoted_target = False
        self._test_until = 0.0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setWindowTitle("Overlay de traducción")
        self._topmost = QTimer(self, interval=250, timeout=self.keep_on_top)
        self._expire = QTimer(self, interval=100, timeout=self._expire_entries)
        self._expire.start()
        self._fading: list[tuple[_Entry, float]] = []   # parches que se están yendo
        self._gone: dict[str, float] = {}                # textos que el rastreador vio desaparecer
        self._gone_seen: dict[str, float] = {}           # ... y cuándo lo vio
        self._anim = QTimer(self, interval=16, timeout=self._tick)  # ~60 fps solo mientras algo se anima
        self.font_matcher = None  # FontMatcher: fuente parecida a la del juego para cada estilo de texto
        self._match = None
        self._plate = None
        self._plate_cache: dict[int, tuple] = {}
        self._live_plates: dict[str, tuple] = {}   # clave -> (fondo animado del momento, cuándo llegó)
        # clave -> (fuente elegida, tamaño): se decide UNA vez por frase. Cada lectura del OCR mide la letra algo
        # distinta; si se volviera a elegir en cada una, la traducción "tiembla" (cambia de fuente y tamaño)
        self._font_locks: dict[str, tuple] = {}
        self._last_tick = time.monotonic()
        self._waiting: dict[str, float] = {}   # textos aún sin traducción -> desde cuándo
        self._wait_since = 0.0                 # «Traduciendo…»: desde cuándo hay espera seguida
        self._wait_last = 0.0                  # ... y la última vez que la hubo
        self._hint_shown = False

    # ------------------------------------------------------------ native
    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._apply_native)
        self._topmost.start()

    def hideEvent(self, event):
        self._topmost.stop()
        super().hideEvent(event)

    def _apply_native(self) -> None:
        if not IS_WINDOWS:
            return
        hwnd = int(self.winId())
        if self.allow_capture():
            win32.include_in_capture(hwnd)
            ok = False  # el pipeline filtrará su propio texto
        else:
            ok = win32.exclude_from_capture(hwnd)
        win32.make_noactivate(hwnd)
        win32.force_topmost(hwnd)
        if ok != self.excluded:
            self.excluded = ok
            self.capture_excluded.emit(ok)

    def allow_capture(self) -> bool:
        """Visible en streams/grabaciones solo si la app no va a leer su propia traducción
        (lo decide la ventana principal según cómo se captura el juego)."""
        return self.capture_visible

    def set_capture_visible(self, on: bool) -> None:
        if on != self.capture_visible:
            self.capture_visible = on
            if self.isVisible():
                self._apply_native()

    def keep_on_top(self) -> None:
        """Muchos juegos en ventana sin bordes se marcan "siempre encima" y lo reafirman al recibir
        el foco. Se les quita esa marca (sin tocar su tamaño ni su foco) y el overlay vuelve arriba."""
        if not (IS_WINDOWS and self.isVisible()):
            return
        if self.target_hwnd and win32.is_topmost(self.target_hwnd):
            if win32.remove_topmost(self.target_hwnd) and not self._demoted_target:
                self._demoted_target = True
                log.info("El juego estaba en 'siempre encima'; se le ha quitado para que no tape el overlay")
        win32.force_topmost(int(self.winId()))

    # -------------------------------------------------------------- test
    def show_test(self, seconds: float = 5.0) -> None:
        self._test_until = time.monotonic() + seconds
        self.update()
        QTimer.singleShot(int(seconds * 1000) + 50, self.update)

    def _paint_test(self, p: QPainter) -> None:
        if time.monotonic() > self._test_until:
            return
        font = self._font(max(16, self.cfg.font_size + 6))
        p.setFont(font)
        text = "✓ Hiladia se ve encima del juego"
        br = QFontMetrics(font).boundingRect(text)
        box = QRectF(0, 0, br.width() + 48, br.height() + 32)
        box.moveCenter(QRectF(self.rect()).center())
        p.setPen(QPen(QColor(ACCENT), 3))
        p.setBrush(QColor(14, 17, 22, 235))
        p.drawRoundedRect(box, 12, 12)
        p.setPen(QColor(ACCENT))
        p.drawText(box, Qt.AlignCenter, text)

    # ------------------------------------------------------------- items
    def update_result(self, result: StepResult) -> None:
        if result.paused:
            self.clear()  # el jugador está en otra ventana
            return
        now = time.monotonic()
        for k in getattr(result, "drop", ()) or ():
            if k in self.entries:   # el pipeline sabe que ya no vale (aunque la imagen parezca quieta): fuera ya
                self._fade_out(k, now)
        on_screen = {it.key for it in result.items}
        self._note_waiting(result, now)
        for it in result.items:
            if INSTANT[0] and it.live:
                it = replace(it, translation=None, live=False)   # la provisional de un texto a medio escribir: no
            if it.translation is None:
                if it.stuck:
                    continue  # el traductor no supo traducirlo: no hay nada que esperar
                # Aún sin traducir: si en ese mismo sitio ya hay una traducción de un texto casi igual
                # (el OCR leyó una letra distinta), se mantiene en pantalla en vez de quitarla.
                # Solo un rato: si el texto de debajo ya es otro, la traducción vieja no puede quedarse.
                # ("De golpe": también si es un trozo de lo nuevo o al revés, p. ej. dos líneas que ahora se leen como un
                # párrafo: la de antes sigue hasta que llegue la traducción nueva y entonces se cambian de una vez)
                # (solo si lo nuevo está hecho de textos que ya estaban traducidos; si trae texto nuevo, es otra frase
                # que se está escribiendo y la vieja no se queda)
                parts = [e for e in self.entries.values()
                         if _overlap(e.item.rect, it.rect) > 0.6 and _part_of(e.item.key, it.key)]
                regroup = INSTANT[0] and len(parts) >= 2 and sum(len(_plain(e.item.key)) for e in parts) \
                    >= 0.85 * len(_plain(it.key))
                for k, e in list(self.entries.items()):
                    if _overlap(e.item.rect, it.rect) <= 0.5:
                        continue
                    if regroup and any(e is q for q in parts) and now - e.confirmed < HOLD_MAX:
                        e.last_seen = now
                        on_screen.add(e.item.key)
                        continue
                    if now - e.confirmed < KEEP_ALIVE_SECONDS and _overlap(e.item.rect, it.rect) > 0.6 \
                            and (_similar(e.item.key, it.key) or _grows(e.item.key, it.key)):
                        e.last_seen = now
                        on_screen.add(e.item.key)
                    elif k not in on_screen and _different(e.item.key, it.key):
                        # en ese sitio ya hay OTRO texto (la frase siguiente empieza a escribirse): la traducción
                        # de la anterior se quita ya, no cuando el OCR deje de leerla del todo
                        self._fade_out(k, now)
                continue
            if _same_text(it.translation, it.original):
                continue  # la traducción es igual ("No", "Fender"): no hace falta taparlo
            if self._gone.get(it.key, 0.0) > now:
                if getattr(result, "grab_t", 0.0) <= self._gone_seen.get(it.key, now):
                    continue  # el rastreador vio que ya no está: esta lectura del OCR es de antes
                # el OCR lo ha leído DESPUÉS de que el rastreador lo diera por perdido: sigue ahí (un botón que
                # se ilumina, un fondo animado). Vuelve sin más.
                self._gone.pop(it.key, None)
                self._gone_seen.pop(it.key, None)
            e = self.entries.get(it.key)
            if e is not None:
                self._refresh(e, it, now)
                continue
            # lo que había en ese sitio: casi el mismo recuadro, o uno que se solapa bastante con OTRO texto (la frase
            # siguiente en el mismo cuadro, de otro tamaño): si no, quedarían dos traducciones una encima de otra
            olds = [k for k, o in self.entries.items()
                    if _overlap(o.item.rect, it.rect) > 0.6
                    or (_overlap(o.item.rect, it.rect) > 0.3 and k not in on_screen and _different(k, it.key))]
            heir = next((self.entries[k] for k in olds
                         if _grows(self.entries[k].item.key, it.key) or _similar(self.entries[k].item.key, it.key)),
                        None)
            if heir is None:
                # El mismo texto, ya traducido, que se ha desplazado (menú que entra deslizándose, bocadillo que
                # sigue a un personaje): no es un texto nuevo. Conserva su parche, que se mueve hasta el sitio
                # nuevo, sin desvanecerse ni volver a "escribirse".
                moved = self._moved_twin(it, on_screen)
                if moved is not None:
                    heir = moved
                    olds.append(moved.item.key)
            if heir is not None:
                on_screen.add(heir.item.key)
                if self._should_wait(heir, it, now):
                    heir.last_seen = now   # sigue la de antes un momento: menos saltos mientras se escribe
                    olds.remove(heir.item.key)
                    for k in olds:
                        self._fade_out(k, now)
                    continue
                heir_key = heir.item.key
                if INSTANT[0] and heir.ready_at and self._keep_heir(heir, it, now):
                    on_screen.add(heir.item.key)
                    for k in olds:
                        if k != heir_key:
                            self._fade_out(k, now)
                    continue
            for k in olds:
                if heir is not None and k == heir.item.key:
                    del self.entries[k]   # la nueva hereda su sitio: no hace falta desvanecerla
                else:
                    self._fade_out(k, now)
            new = self._new_entry(it, now, heir)
            if INSTANT[0] and heir is not None and heir.ready_at and not getattr(it, "provisional", False):
                # la misma frase, más larga (el juego la sigue escribiendo): sin hueco ni fundido, y con la misma letra
                new.ready_at = heir.ready_at
                lock = self._font_locks.get(heir.item.key)
                if lock is not None and heir.item.style is not None and it.style is not None \
                        and heir.item.style.sig == it.style.sig:
                    self._font_locks[it.key] = lock
            self.entries[it.key] = new
        if result.changed and result.items is not None:
            # Lectura nueva del OCR: lo que ya no aparece (ni lo ve el rastreador) se quita enseguida
            for k, e in list(self.entries.items()):
                if k in on_screen or e.pending is not None:
                    e.missed = 0
                elif now - e.tracker_seen > TRACKED_PERSIST:
                    e.missed += 1
                    # Si el rastreador lo seguía y ya no lo ve, basta una lectura; si no hay rastreador,
                    # se espera a una segunda (el OCR a veces se salta un texto que sigue ahí)
                    # (las frases de una cinemática ya vista se quitan a la primera: se sabe exactamente cuándo
                    # deja de verse la del juego)
                    if e.missed >= (1 if (e.tracker_seen or getattr(e.item, "instant", False)) else 2):
                        self._fade_out(k, now)
        self._start_anim()
        self.update()

    def _moved_twin(self, it: TranslatedItem, on_screen: set) -> _Entry | None:
        """Entrada del mismo texto (o casi: el OCR lee peor lo que se mueve) en otra posición cercana."""
        x, y, w, h = it.rect
        best, best_d = None, None
        for k, e in self.entries.items():
            if k in on_screen:
                continue  # sigue en pantalla con su clave: es otro texto
            ex, ey, ew, eh = e.item.rect
            if not (0.8 <= w / max(1, ew) <= 1.25 and 0.8 <= h / max(1, eh) <= 1.25):
                continue
            same = (k == it.key or (it.translation and it.translation == e.item.translation)
                    or _similar(k, it.key))
            if not same:
                continue
            d = ((x - ex) ** 2 + (y - ey) ** 2) ** 0.5
            if d <= MOVED_REACH * max(h, eh) and (best_d is None or d < best_d):
                best, best_d = e, d
        return best

    def _new_entry(self, it: TranslatedItem, now: float, heir: _Entry | None) -> _Entry:
        e = _Entry(it, now, now)
        if getattr(it, "role", "") != "dialogue":
            e.reveal_from = len(it.translation or "")  # menús y botones: de golpe, como en el juego
        if heir is not None:
            # misma frase que se sigue escribiendo: conserva su sitio y lo ya escrito, sin parpadeo
            e.first_seen, e.shown = heir.first_seen, list(heir.shown)
            e.tracker_seen, e.vel, e.tracked_at = heir.tracker_seen, heir.vel, heir.tracked_at
            e.reveal_from = min(_common_prefix(heir.item.translation or "", it.translation or ""),
                                heir.visible_chars(now))
        if getattr(it, "instant", False):
            e.reveal_from = len(it.translation or "")   # cinemática ya vista: la traducción entera, de golpe
        return e

    def _should_wait(self, e: _Entry, it: TranslatedItem, now: float) -> bool:
        """¿Se deja la traducción anterior un poco más? (el texto del juego se está escribiendo)"""
        if not SMOOTH[0] or getattr(it, "instant", False):
            return False
        if it.live:
            due = e.text_changed + LIVE_INTERVAL          # provisionales: como mucho una cada LIVE_INTERVAL
        elif e.item.live or (e.pending is not None and e.pending.live):
            # la definitiva de un texto que se estaba escribiendo: un momento de calma antes de ponerla
            due = e.pending_due if (e.pending is not None and not e.pending.live) else now + SETTLE
        else:
            return False
        if due <= now:
            e.pending = None
            return False
        e.pending, e.pending_due = it, due
        return True

    def _refresh(self, e: _Entry, it: TranslatedItem, now: float) -> None:
        old = e.item.style
        if INSTANT[0] and e.ready_at and old is not None:
            # ya se ve: su aspecto (letra, colores, fondo) no se vuelve a tocar; las lecturas varían un poco y cada
            # cambio se notaría
            it = replace(it, style=old)
            if not getattr(e.item, "provisional", False) and e.item.translation \
                    and (it.translation or "") != e.item.translation:
                it = replace(it, translation=e.item.translation)   # ni su texto: se puso una vez y se queda
        elif old is not None and it.style is not None and it.style is not old:
            # la misma frase: misma letra, tamaño y color que la primera vez (las lecturas varían un poco)
            it = replace(it, style=replace(it.style, line_h=old.line_h, sig=old.sig, fg=old.fg, lines=old.lines,
                                           bg=old.bg))
        tol = max(3.0, 0.12 * e.item.rect[3])
        if all(abs(a - b) <= tol for a, b in zip(e.item.rect, it.rect)):
            it = replace(it, rect=e.item.rect)   # el OCR mide el recuadro algo distinto cada vez: que no baile
        if now - e.tracked_at < TRACK_TRUST and e.item.rect[2:] == it.rect[2:]:
            # el rastreador lo está moviendo y sabe dónde está AHORA; la lectura del OCR es de hace un momento.
            # (Si hace rato que no lo mueve, vale el OCR: el texto ya se paró donde lo ha leído.)
            it = replace(it, rect=e.item.rect)
        if not INSTANT[0] and self._held(e, now) and not getattr(it, "provisional", False):
            # llegó la buena mientras se esperaba: se pone esa directamente (la provisional no llegó a verse)
            e.first_seen = e.reveal_start = e.text_changed = now
            e.reveal_from = 0 if getattr(it, "role", "") == "dialogue" else len(it.translation or "")
        elif (it.translation or "") != (e.item.translation or ""):
            # traducción mejor (la buena llegó en segundo plano): se reescribe desde donde cambia
            e.reveal_from = min(_common_prefix(e.item.translation or "", it.translation or ""), e.visible_chars(now))
            e.reveal_start = e.text_changed = now
        e.item, e.last_seen, e.confirmed, e.missed = it, now, now, 0

    def _held(self, e: _Entry, now: float) -> bool:
        """¿Aún no se enseña? Sin "de golpe": se espera un poco a la traducción buena antes de la provisional. Con
        "de golpe": hasta tenerlo todo listo (la buena y la letra del juego); entonces se pone de una vez."""
        if INSTANT[0]:
            if e.ready_at:
                return False
            age = now - e.first_seen
            if getattr(e.item, "provisional", False) and age < HOLD_MAX:
                return True
            if age < FONT_WAIT and not self._font_known(e.item):
                return True
            e.ready_at = now
            return False
        return bool(getattr(e.item, "provisional", False)) and SMOOTH[0] and now - e.first_seen < PROVISIONAL_WAIT

    def _font_known(self, item: TranslatedItem) -> bool:
        """¿Se sabe ya con qué letra va? (o no hace falta: sin imitar la letra del juego)"""
        st = item.style
        if (st is None or not self.cfg.match_game_style or not getattr(self.cfg, "match_font", True)
                or self.font_matcher is None or not getattr(st, "sig", "")):
            return True
        if item.key in self._font_locks:
            return True
        m = self.font_matcher
        if st.sig in getattr(m, "matches", {}):
            return True    # ya buscada (aunque no se encontrara ninguna parecida)
        return m.get(st.sig, allow_any=getattr(item, "role", "") == "dialogue") is not None

    def _keep_heir(self, heir: _Entry, it: TranslatedItem, now: float) -> bool:
        """"De golpe": lo que ya se ve se queda tal cual si llega casi lo mismo. La misma frase leída con alguna
        letra distinta conserva su traducción, letra y fondo; si la nueva es más larga pero aún sin la traducción
        buena, se queda la de antes hasta que llegue (sin hueco ni versiones intermedias)."""
        if getattr(heir.item, "provisional", False) or not heir.item.translation:
            return False
        grows = _grows(heir.item.key, it.key)
        if grows and not getattr(it, "provisional", False):
            return False   # frase más larga con su traducción buena: entrada nueva (sin hueco, ver arriba)
        if not grows and not _similar(heir.item.key, it.key):
            return False
        old_key = heir.item.key
        if grows:
            heir.last_seen = now   # la de antes sigue un poco, hasta que llegue la buena de la frase entera
            return True
        del self.entries[old_key]
        lock = self._font_locks.pop(old_key, None)
        if lock is not None:
            self._font_locks[it.key] = lock
        tol = max(3.0, 0.12 * heir.item.rect[3])
        rect = heir.item.rect if all(abs(a - b) <= tol for a, b in zip(heir.item.rect, it.rect)) else it.rect
        heir.item = replace(it, translation=heir.item.translation, style=heir.item.style, rect=rect)
        heir.last_seen = heir.confirmed = now
        heir.missed = 0
        self.entries[it.key] = heir
        return True

    # ------------------------------------------------- «Traduciendo…»
    def _note_waiting(self, result: StepResult, now: float) -> None:
        keys = set()
        for it in result.items or ():
            if (it.translation is None or (INSTANT[0] and it.live)) and not it.stuck:
                keys.add(it.key)
                self._waiting.setdefault(it.key, now)
        for k in [k for k in self._waiting if k not in keys]:
            del self._waiting[k]

    def _hint_on(self, now: float) -> bool:
        """¿Se enseña «Traduciendo…»? Hay frases esperando su traducción (o preparándose) desde hace un momento."""
        if not (INSTANT[0] and getattr(self.cfg, "translating_hint", True)):
            return False
        waiting = any(now - t < HINT_FORGET for t in self._waiting.values()) or any(
            not e.ready_at and now - e.first_seen < HOLD_MAX for e in self.entries.values())
        if waiting:
            if now - self._wait_last > HINT_LINGER:
                self._wait_since = now
            self._wait_last = now
        return now - self._wait_last <= HINT_LINGER and self._wait_last - self._wait_since >= HINT_AFTER

    def _paint_hint(self, p: QPainter) -> None:
        font = QFont(self.cfg.font_family)
        font.setPixelSize(13)
        p.setFont(font)
        text = "Traduciendo…"
        fm = QFontMetrics(font)
        w, h = fm.horizontalAdvance(text) + 20, fm.height() + 8
        box = QRectF(self.width() - w - 12, 12, w, h)
        p.setOpacity(1.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(14, 17, 22, 165))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.setPen(QColor(230, 232, 236, 210))
        p.drawText(box, Qt.AlignCenter, text)

    def _apply_pending(self, e: _Entry, now: float) -> None:
        it, e.pending = e.pending, None
        if it is None or self.entries.get(e.item.key) is not e:
            return
        del self.entries[e.item.key]
        new = self._new_entry(it, now, e)
        new.reveal_start = new.text_changed = now
        self.entries[it.key] = new

    def _fade_out(self, key: str, now: float) -> None:
        e = self.entries.pop(key, None)
        if e is not None and now - e.first_seen > 0.05 and SMOOTH[0]:
            self._fading.append((e, now))
        self._start_anim()

    def apply_moves(self, moves: dict) -> None:
        """El rastreador encontró textos desplazados: los parches se mueven con ellos (suavemente)."""
        now = time.monotonic()
        for key, rect in moves.items():
            e = self.entries.get(key)
            if e is None or e.item.rect == tuple(rect):
                continue
            dt = now - e.tracked_at
            if 0.0 < dt < 0.3:
                vx = (rect[0] - e.item.rect[0]) / dt
                vy = (rect[1] - e.item.rect[1]) / dt
                e.vel = (0.5 * e.vel[0] + 0.5 * vx, 0.5 * e.vel[1] + 0.5 * vy)
            else:
                e.vel = (0.0, 0.0)
            e.item = replace(e.item, rect=tuple(rect))
            e.last_seen = e.tracked_at = e.tracker_seen = now
        self._start_anim()

    def apply_seen(self, keys: list) -> None:
        """El rastreador sigue viendo estos textos en su sitio: siguen en pantalla aunque el OCR falle."""
        now = time.monotonic()
        for k in keys:
            e = self.entries.get(k)
            if e is not None:
                e.tracker_seen = e.last_seen = now

    def apply_plates(self, plates: dict) -> None:
        """El rastreador manda el fondo limpio del fotograma actual de los botones que se animan."""
        now = time.monotonic()
        for k, live in plates.items():
            if live is None:
                self._live_plates.pop(k, None)
            else:
                self._live_plates[k] = (live, now)
        for k in [k for k in self._live_plates if k not in self.entries]:
            del self._live_plates[k]
        self._prune_locks()
        self.update()

    def apply_gone(self, keys: list) -> None:
        """El rastreador vio que estos textos ya no están: su traducción se va al momento."""
        now = time.monotonic()
        for k in keys:
            if k in self.entries:
                self._gone[k] = now + GONE_BLOCK
                self._gone_seen[k] = now
                self._fade_out(k, now)
        self.update()

    def _prune_locks(self) -> None:
        if len(self._font_locks) > 2 * len(self.entries) + 50:
            alive = set(self.entries) | {e.item.key for e, _ in self._fading}
            self._font_locks = {k: v for k, v in self._font_locks.items() if k in alive}

    def clear(self) -> None:
        self.entries.clear()
        self._fading.clear()
        self.update()

    def _expire_entries(self) -> None:
        now = time.monotonic()
        old = [k for k, e in self.entries.items() if now - e.last_seen > self.persist and e.pending is None]
        for k in old:
            self._fade_out(k, now)
        for k in [k for k, t in self._gone.items() if t < now]:
            del self._gone[k]
            self._gone_seen.pop(k, None)
        hint = self._hint_on(now)
        # "de golpe": ¿alguna traducción ya está lista para ponerse? (se mira 10 veces por segundo, no en cada imagen)
        ready = INSTANT[0] and any(not e.ready_at and not self._held(e, now) for e in list(self.entries.values()))
        if old or hint != self._hint_shown or ready:
            self.update()

    # ------------------------------------------------------------ animación
    def _start_anim(self) -> None:
        if not self._anim.isActive():
            self._last_tick = time.monotonic()
            self._anim.start()

    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.1, now - self._last_tick))
        self._last_tick = now
        busy = False
        for e in list(self.entries.values()):
            if e.pending is not None and e.pending_due <= now:
                self._apply_pending(e, now)
        for e in self.entries.values():
            # (lo que aún se prepara sin verse no necesita 60 imágenes por segundo: lo mira _expire_entries)
            busy |= e.pending is not None or (not INSTANT[0] and self._held(e, now))
            busy |= self._step_motion(e, now, dt)
            busy |= e.visible_chars(now) < len(e.item.translation or "") or now - e.first_seen < FADE_IN
        self._fading = [(e, t) for e, t in self._fading if now - t < FADE_OUT]
        busy |= bool(self._fading)
        self.update()
        if not busy:
            self._anim.stop()

    @staticmethod
    def _step_motion(e: _Entry, now: float, dt: float) -> bool:
        """Acerca la posición dibujada a la real, adelantándose un poco si el texto se está moviendo."""
        x, y, w, h = e.item.rect
        tracking = now - e.tracked_at < 0.25
        # el rastreador va unos ~30 ms por detrás de la pantalla: se adelanta un poco en la dirección del movimiento
        lead = min(now - e.tracked_at + 0.03, 0.1) if tracking else 0.0
        tx, ty = x + e.vel[0] * lead, y + e.vel[1] * lead
        sx, sy = e.shown[0], e.shown[1]
        dx, dy = tx - sx, ty - sy
        if abs(dx) > 300 or abs(dy) > 300:   # salto grande (otro sitio): directo
            sx, sy = tx, ty
        else:
            # siguiendo al rastreador, casi pegado (~30 ms); si no, un poco más suave (~45 ms)
            k = min(1.0, dt * (34.0 if tracking else 22.0))
            sx, sy = sx + dx * k, sy + dy * k
        e.shown = [sx, sy, float(w), float(h)]
        return abs(tx - sx) > 0.5 or abs(ty - sy) > 0.5

    def apply_style(self, cfg: OverlayConfig) -> None:
        self.cfg = cfg
        SMOOTH[0] = getattr(cfg, "smooth", True)
        INSTANT[0] = getattr(cfg, "instant_text", True)
        self.update()

    # ----------------------------------------------------------- helpers
    def _font(self, size: int | None = None) -> QFont:
        f = QFont(self.cfg.font_family)
        f.setPointSizeF(float(size or self.cfg.font_size))
        f.setWeight(QFont.DemiBold)
        return f

    def _bg(self) -> QColor:
        c = QColor(self.cfg.bg_color)
        c.setAlphaF(max(0.0, min(1.0, self.cfg.bg_opacity)))
        return c


class PanelOverlay(OverlayBase):
    """Panel tipo subtítulos. Se mueve/redimensiona en "modo edición" (Ctrl+Alt+E)."""

    geometry_committed = Signal(list)
    edit_mode_changed = Signal(bool)
    GRIP = 28

    def __init__(self, cfg: OverlayConfig):
        super().__init__(cfg, cfg.persist_seconds)
        self.edit_mode = False
        self._drag_from: QPoint | None = None
        self._resizing = False
        self._start_geom = QRect()
        self.setMinimumSize(220, 90)
        if cfg.panel_geometry and len(cfg.panel_geometry) == 4:
            self.setGeometry(QRect(*cfg.panel_geometry))
            if not any(s.geometry().intersects(self.geometry()) for s in QGuiApplication.screens()):
                self._default_geometry()
        else:
            self._default_geometry()

    def _default_geometry(self) -> None:
        g = QGuiApplication.primaryScreen().availableGeometry()
        w, h = int(g.width() * 0.55), int(g.height() * 0.3)
        self.setGeometry(g.x() + (g.width() - w) // 2, g.y() + g.height() - h - int(g.height() * 0.05), w, h)

    def apply_style(self, cfg: OverlayConfig) -> None:
        self.persist = cfg.persist_seconds
        super().apply_style(cfg)

    def set_edit_mode(self, on: bool) -> None:
        if on == self.edit_mode:
            return
        self.edit_mode = on
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowTransparentForInput, not on)
        self.setCursor(Qt.SizeAllCursor if on else Qt.ArrowCursor)
        if visible or on:
            self.show()
        if not on:
            self.geometry_committed.emit([self.x(), self.y(), self.width(), self.height()])
        self.edit_mode_changed.emit(on)
        self.update()

    # ------------------------------------------------------------ mouse (solo en modo edición)
    def mousePressEvent(self, e):
        if not self.edit_mode or e.button() != Qt.LeftButton:
            return
        pos = e.position().toPoint()
        self._resizing = pos.x() > self.width() - self.GRIP and pos.y() > self.height() - self.GRIP
        self._drag_from = e.globalPosition().toPoint()
        self._start_geom = self.geometry()

    def mouseMoveEvent(self, e):
        if not self.edit_mode:
            return
        pos = e.position().toPoint()
        in_grip = pos.x() > self.width() - self.GRIP and pos.y() > self.height() - self.GRIP
        if self._drag_from is None:
            self.setCursor(Qt.SizeFDiagCursor if in_grip else Qt.SizeAllCursor)
            return
        delta = e.globalPosition().toPoint() - self._drag_from
        g = QRect(self._start_geom)
        if self._resizing:
            g.setWidth(max(self.minimumWidth(), g.width() + delta.x()))
            g.setHeight(max(self.minimumHeight(), g.height() + delta.y()))
        else:
            g.moveTopLeft(g.topLeft() + delta)
        self.setGeometry(g)

    def mouseReleaseEvent(self, e):
        if self._drag_from is not None:
            self._drag_from = None
            self.geometry_committed.emit([self.x(), self.y(), self.width(), self.height()])

    def mouseDoubleClickEvent(self, e):
        if self.edit_mode:
            self.set_edit_mode(False)

    # ------------------------------------------------------------ paint
    def _visible_entries(self) -> list[_Entry]:
        entries = sorted(self.entries.values(), key=lambda e: e.first_seen)[-self.cfg.max_items:]
        return sorted(entries, key=lambda e: (e.item.rect[1], e.item.rect[0]))  # orden de lectura en pantalla

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        pad = 14
        w = self.width() - 2 * pad
        if self.edit_mode:
            p.setBrush(self._bg())
            p.setPen(QPen(QColor(ACCENT), 3, Qt.DashLine))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 12, 12)
            p.setPen(QColor(ACCENT))
            p.setFont(self._font(max(10, self.cfg.font_size - 4)))
            p.drawText(self.rect().adjusted(pad, pad, -pad, -pad), Qt.AlignCenter | Qt.TextWordWrap,
                       "Arrastra para mover · esquina inferior derecha para cambiar el tamaño\n"
                       "Doble clic o Ctrl+Alt+E para terminar")
            p.drawLine(self.width() - 8, self.height() - 22, self.width() - 22, self.height() - 8)
            p.drawLine(self.width() - 8, self.height() - 14, self.width() - 14, self.height() - 8)
            p.end()
            return

        entries = self._visible_entries()
        if not entries:
            self._paint_test(p)
            p.end()
            return
        f_main = self._font()
        f_orig = self._font(max(9, int(self.cfg.font_size * 0.7)))
        fm_main, fm_orig = QFontMetrics(f_main), QFontMetrics(f_orig)
        blocks = []
        for e in entries:
            tr = _plain(e.item.translation or "")
            h_tr = fm_main.boundingRect(QRect(0, 0, w, 100000), Qt.TextWordWrap, tr).height()
            h_or = (fm_orig.boundingRect(QRect(0, 0, w, 100000), Qt.TextWordWrap, _plain(e.item.original)).height()
                    if self.cfg.show_original else 0)
            blocks.append((e, h_or, h_tr))
        gap = 10
        total = sum(h_or + h_tr + (4 if h_or else 0) for _, h_or, h_tr in blocks) + gap * (len(blocks) - 1)
        # Si no cabe, se quitan los más antiguos (arriba)
        while len(blocks) > 1 and total + 2 * pad > self.height():
            _, h_or, h_tr = blocks.pop(0)
            total -= h_or + h_tr + (4 if h_or else 0) + gap
        box_h = min(self.height(), total + 2 * pad)
        top = self.height() - box_h  # anclado abajo, como unos subtítulos
        p.setPen(Qt.NoPen)
        p.setBrush(self._bg())
        p.drawRoundedRect(QRectF(0, top, self.width(), box_h), 12, 12)
        y = top + pad
        text_color = QColor(self.cfg.text_color)
        orig_color = QColor(self.cfg.text_color)
        orig_color.setAlphaF(0.65)
        for e, h_or, h_tr in blocks:
            if h_or:
                p.setFont(f_orig)
                p.setPen(orig_color)
                p.drawText(QRect(pad, y, w, h_or), Qt.TextWordWrap, _plain(e.item.original))
                y += h_or + 4
            p.setFont(f_main)
            p.setPen(text_color)
            p.drawText(QRect(pad, y, w, h_tr), Qt.TextWordWrap, _plain(e.item.translation or ""))
            y += h_tr + gap
        self._paint_test(p)
        p.end()


class InplaceOverlay(OverlayBase):
    """Pinta cada traducción encima del texto original, en su misma posición."""

    def __init__(self, cfg: OverlayConfig):
        super().__init__(cfg, persist_seconds=2.0)  # aguanta un par de lecturas en las que el OCR falla
        self._source_rect: tuple[int, int, int, int] | None = None

    def cover(self, rect: tuple[int, int, int, int]) -> None:
        if rect == self._source_rect:
            return
        self._source_rect = rect
        self.setGeometry(physical_to_logical(*rect))
        if IS_WINDOWS and self.isVisible():
            win32.set_window_rect(int(self.winId()), *rect)  # exacto en píxeles físicos

    def showEvent(self, event):
        super().showEvent(event)
        if IS_WINDOWS and self._source_rect:
            QTimer.singleShot(0, lambda: win32.set_window_rect(int(self.winId()), *self._source_rect))

    def update_result(self, result: StepResult) -> None:
        if result.source_rect:
            self.cover(result.source_rect)
        super().update_result(result)

    def _to_local(self, rect: tuple[int, int, int, int]) -> QRectF:
        ox, oy = (self._source_rect or (0, 0, 0, 0))[:2]
        dpr = self.devicePixelRatioF() or 1.0
        x, y, w, h = rect
        return QRectF((x - ox) / dpr, (y - oy) / dpr, w / dpr, h / dpr)

    def paintEvent(self, _event):
        now = time.monotonic()
        testing = now <= self._test_until
        hint = self._hint_on(now)
        self._hint_shown = hint
        if not self.entries and not self._fading and not testing and not hint:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        dpr = self.devicePixelRatioF() or 1.0
        drawn: list[tuple[TranslatedItem, float, int]] = []   # (elemento en su posición dibujada, opacidad, letras)
        for e in self.entries.values():
            if self._held(e, now):
                continue  # aún no: la buena está a punto de llegar
            if INSTANT[0]:
                alpha = 1.0   # de golpe: ya estaba todo preparado, aparece entera de una vez
            else:
                start = e.first_seen + (PROVISIONAL_WAIT if getattr(e.item, "provisional", False) else 0.0)
                alpha = min(1.0, (now - start) / FADE_IN) if SMOOTH[0] else 1.0
            drawn.append((self._placed(e), alpha, e.visible_chars(now)))
        for e, t in self._fading:
            alpha = max(0.0, 1.0 - (now - t) / FADE_OUT)
            if alpha > 0:
                drawn.append((self._placed(e), alpha, e.visible_chars(now)))
        # Botones con icono de tecla cuyo fondo se ha limpiado: se recolocan icono y texto (fila entera)
        icon_items = [d for d in drawn if self._icon_ready(d[0])]
        if icon_items:
            # los botones sin icono de la misma fila también se colocan con ellos (si no, al recolocar la fila
            # un texto más largo pisaría al de al lado: "Reproducción automática" encima de "Historial")
            boxes_i = [self._to_local(d[0].rect) for d in icon_items]
            for d in drawn:
                if any(d is c for c in icon_items) or not self._row_companion(d[0]):
                    continue
                b = self._to_local(d[0].rect)
                if any(min(b.bottom(), ib.bottom()) - max(b.y(), ib.y()) > 0.5 * min(b.height(), ib.height())
                       and 0.7 <= b.height() / max(1.0, ib.height()) <= 1.4 for ib in boxes_i):
                    icon_items.append(d)
            ids = {id(d[0]) for d in icon_items}
            others = [self._to_local(d[0].rect) for d in drawn if id(d[0]) not in ids]
            self._paint_icon_rows(p, icon_items, dpr, others)
            done = {id(d[0]) for d in icon_items}
            drawn = [d for d in drawn if id(d[0]) not in done] + [(d[0], 0.0, 0) for d in icon_items]
        boxes = [self._to_local(it.rect) for it, _, _ in drawn]
        for (it, alpha, chars), box in zip(drawn, boxes):
            if alpha <= 0.0:
                continue  # ya dibujado (fila de botones); sigue contando como vecino de los demás
            row = [b for b in boxes if b is not box
                   and min(b.bottom(), box.bottom()) - max(b.y(), box.y()) > 0.4 * min(b.height(), box.height())]
            # límite derecho: el siguiente texto de la misma fila (para no pisar botones vecinos)
            right = [b.x() - max(8.0, b.height() * 1.1) for b in row if b.x() > box.x()]  # sitio para iconos
            # límite izquierdo: el texto anterior de la fila (si hay que ensanchar, se gana sitio por ahí)
            left = [b.right() + 8.0 for b in row if b.x() < box.x()]
            p.setOpacity(alpha)
            self._paint_item(p, it, dpr, min(right + [self.width() - 4.0]), max(left + [4.0]), chars)
        p.setOpacity(1.0)
        if hint:
            self._paint_hint(p)
        self._paint_test(p)
        p.end()

    @staticmethod
    def _placed(e: _Entry) -> TranslatedItem:
        """El elemento en su posición dibujada. Si va «al lado» (cinemática grabándose con una captura que ve el
        overlay), en su sitio aparte y en un recuadro propio: no tapa el texto original."""
        aside = getattr(e.item, "aside", None)
        if aside:
            return replace(e.item, rect=tuple(int(v) for v in aside), style=None)
        return replace(e.item, rect=tuple(int(round(v)) for v in e.shown))

    # ------------------------------------------------------- filas de botones con icono
    def _icon_ready(self, item: TranslatedItem) -> bool:
        st = item.style
        return (st is not None and getattr(st, "icon_img", None) is not None and bool(getattr(st, "icon_rect", ()))
                and self._plate_for(item) is not None)

    def _row_companion(self, item: TranslatedItem) -> bool:
        """Botón sin icono que puede ir en una fila de botones con icono: una línea, corto, con fondo limpio."""
        st = item.style
        return (st is not None and st.lines <= 1 and getattr(item, "role", "") != "dialogue"
                and not getattr(st, "inline_imgs", None) and len((item.translation or "").split()) <= 4
                and self._plate_for(item) is not None)

    def _label_font(self, item: TranslatedItem, dpr: float) -> tuple[QFont, QColor]:
        st = item.style
        self._match = None
        fg = QColor(*st.fg)
        bg = QColor(*st.bg)
        if not _legible(bg, fg):
            fg = QColor("white") if bg.lightnessF() < 0.5 else QColor("black")
        if self._plate_for(item) is not None:
            fg = _readable_on_plate(fg, st)
        px = max(11, int(st.line_h / dpr * 0.8))
        if getattr(self.cfg, "match_font", True) and self.font_matcher is not None:
            self._match = self.font_matcher.get(getattr(st, "sig", ""), allow_any=False)
            if self._match is not None:
                px = max(11, int(round(self._match.px_per_line * st.line_h / dpr)))
        # que las letras no sean más altas que las del botón original
        box_h = item.rect[3] / dpr
        while px > 10 and QFontMetrics(self._font_px(px)).height() > box_h * 1.05:
            px -= 1
        return self._font_px(px), fg

    def _paint_icon_rows(self, p: QPainter, items: list, dpr: float, others: list | None = None) -> None:
        """«[R] Historial  [O] Reproducción automática»: si la traducción es más larga que el original, la fila
        se recoloca hacia la izquierda (iconos incluidos) en vez de apretar el texto o pisar el botón de al lado.
        Los iconos se borran de su sitio (fondo limpio) y se vuelven a dibujar junto a su texto."""
        rows: list[list] = []
        for d in sorted(items, key=lambda d: d[0].rect[1]):
            box = self._to_local(d[0].rect)
            for row in rows:
                rb = self._to_local(row[0][0].rect)
                if min(rb.bottom(), box.bottom()) - max(rb.y(), box.y()) > 0.4 * min(rb.height(), box.height()):
                    row.append(d)
                    break
            else:
                rows.append([d])
        for row in rows:
            row.sort(key=lambda d: d[0].rect[0])
            layout = []
            for it, alpha, _ in row:
                font, fg = self._label_font(it, dpr)
                match = self._match
                text_box = self._to_local(it.rect)
                if self._icon_ready(it):
                    icon = self._to_local(it.style.icon_rect)
                    gap = max(3.0, text_box.x() - icon.right())
                else:  # botón sin icono en la misma fila
                    icon = QRectF(text_box.x(), text_box.y(), 0.0, text_box.height())
                    gap = 0.0
                width = QFontMetrics(font).horizontalAdvance(it.translation or "")
                layout.append([it, alpha, font, fg, match, icon, text_box, gap, width])
            # de derecha a izquierda, desde donde acababa el último botón (o el borde de la pantalla)
            right = min(max(L[6].right() for L in layout), self.width() - 6.0)
            spacing = [max(14.0, layout[i + 1][5].x() - layout[i][6].right()) for i in range(len(layout) - 1)]
            # lo que hay a la izquierda de la fila (otros textos) no se puede pisar: si no cabe, letra más pequeña
            first_box = layout[0][5]
            left_wall = max([b.right() + 14.0 for b in (others or []) if b.right() <= first_box.x() + 2
                             and min(b.bottom(), first_box.bottom()) - max(b.y(), first_box.y()) > 0.3 * first_box.height()]
                            + [4.0])
            for _ in range(8):
                need = sum(L[8] + L[7] + L[5].width() for L in layout) + sum(
                    max(14.0, layout[i + 1][5].x() - layout[i][6].right()) for i in range(len(layout) - 1))
                if right - need >= left_wall:
                    break
                for L in layout:  # un poco más pequeñas todas, hasta que quepan
                    f = QFont(L[2])
                    f.setPixelSize(max(9, int(f.pixelSize() * 0.92)))
                    L[2] = f
                    L[8] = QFontMetrics(f).horizontalAdvance(L[0].translation or "")
            x_right = right
            for i in range(len(layout) - 1, -1, -1):
                it, alpha, font, fg, match, icon, text_box, gap, width = layout[i]
                text_x = min(text_box.x(), x_right - width)       # solo se mueve si no cabe
                icon_x = text_x - gap - icon.width()
                layout[i] += [text_x, icon_x]
                x_right = icon_x - (spacing[i - 1] if i > 0 else 0)
            for it, alpha, font, fg, match, icon, text_box, gap, width, text_x, icon_x in layout:
                p.setOpacity(alpha)
                qimg, where, _busy = self._plate_for(it)
                p.drawImage(where, qimg)                          # fondo sin el icono ni el texto original
            for it, alpha, font, fg, match, icon, text_box, gap, width, text_x, icon_x in layout:
                p.setOpacity(alpha)
                arr = it.style.icon_img if icon.width() > 0 else None
                if arr is not None:
                    img = QImage(arr.data, arr.shape[1], arr.shape[0], int(arr.strides[0]), QImage.Format_BGR888)
                    p.drawImage(QRectF(icon_x, icon.y(), icon.width(), icon.height()), img)
                self._match = match
                p.setFont(font)
                target = QRectF(text_x, text_box.y() - text_box.height() * 0.2, width + 4, text_box.height() * 1.4)
                flags = Qt.TextSingleLine | Qt.AlignLeft | Qt.AlignVCenter
                shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
                p.setPen(shadow)
                p.drawText(target.translated(1, 1), flags, it.translation or "")
                p.setPen(fg)
                p.drawText(target, flags, it.translation or "")
        p.setOpacity(1.0)
        self._match = None

    def _paint_item(self, p: QPainter, item: TranslatedItem, dpr: float, right_limit: float,
                    left_limit: float = 4.0, chars: int | None = None) -> None:
        self._chars = chars  # letras visibles (la traducción se "escribe"); None = todas
        box = self._to_local(item.rect)
        text = item.translation or ""
        st = item.style
        self._match = None
        self._plate = self._plate_for(item)
        if self.cfg.match_game_style and st is not None:
            bg = QColor(*st.bg)                      # opaco: tiene que tapar el texto original
            fg = QColor(*st.fg)
            if not _legible(bg, fg):
                fg = QColor("white") if bg.lightnessF() < 0.5 else QColor("black")
            start_px = max(11, int(st.line_h / dpr * 0.8))  # misma altura que las letras del juego
            lock = self._font_locks.get(item.key)
            if lock is not None:
                self._match, start_px = lock
            elif getattr(self.cfg, "match_font", True) and self.font_matcher is not None:
                # para las frases, si su estilo aún no tiene fuente, la que más usa el juego; los botones suelen
                # llevar otra, así que esos esperan a la suya
                self._match = self.font_matcher.get(getattr(st, "sig", ""),
                                                    allow_any=getattr(item, "role", "") == "dialogue")
                if self._match is not None:  # la fuente del juego (la más parecida): mismo alto de letra
                    start_px = max(11, int(round(self._match.px_per_line * st.line_h / dpr)))
                    self._font_locks[item.key] = (self._match, start_px)
            else:
                self._font_locks[item.key] = (None, start_px)
        else:
            bg = self._bg()
            bg.setAlphaF(max(0.92, bg.alphaF()))
            fg = QColor(self.cfg.text_color)
            start_px = max(11, int(self.cfg.font_size * 96 / 72))

        # nunca letras gigantes (una lectura rara del tamaño taparía media pantalla un instante)
        start_px = max(11, min(start_px, int(self.height() * 0.08) or start_px))
        if self._plate is not None and st is not None:
            fg = _readable_on_plate(fg, st)
        if st is not None and abs(getattr(st, "angle", 0.0)) >= 4.0 and getattr(st, "rot_size", ()):
            self._paint_rotated(p, box, _plain(text), st, bg, fg, dpr)
            return
        if st is not None and self.cfg.match_game_style and (
                getattr(st, "inline_imgs", None) or (getattr(st, "highlights", None) and "{" in text)):
            self._paint_inline(p, box, text, st, start_px, bg, fg, right_limit, dpr,
                               room=self._room(item, box))
            return
        text = _plain(text)
        width = int(max(box.width(), 60))
        single = st is not None and st.lines <= 1 and "\n" not in text
        if single:
            # Etiquetas de una línea ("Options" -> "Opciones"): no partir; reducir un poco y, si no, ensanchar
            cap = max(box.width(), right_limit - box.x())
            min_px = max(9, int(start_px * 0.65))   # más pequeño ya no se lee bien
            px = start_px
            # (una frase de diálogo tiene sitio a la derecha: no se encoge para ocupar lo mismo que el inglés)
            # (hasta dejar a la derecha el mismo margen que a la izquierda)
            room = self._room(item, box)
            while px > min_px and (QFontMetrics(self._font_px(px)).horizontalAdvance(text) > cap
                                   or (px > start_px * 0.75 and
                                       QFontMetrics(self._font_px(px)).horizontalAdvance(text) > room)):
                px -= 1
            font = self._font_px(px)
            fm = QFontMetrics(font)
            if fm.horizontalAdvance(text) > cap and " " in text.strip():
                # No cabe en una línea sin pisar el botón de al lado ("Reproducción automática"):
                # en dos líneas dentro del alto del botón suele caber con una letra más grande.
                two = self._fit_two_lines(text, cap, box.height(), start_px)
                if two is not None:
                    px2, font2, br2 = two
                    top = box.y() + (box.height() - br2.height()) / 2  # centrado en el botón
                    box2 = QRectF(box.x(), top, box.width(), br2.height())
                    self._draw_patch(p, box2, br2.width() + 4, br2, px2, font2, text, bg, fg)
                    return
            # Nunca se corta la palabra ("Opcion|es"): si no cabe, el parche gana sitio hacia la izquierda
            # (hasta el texto anterior de la fila) y, si aún falta, sobresale por la derecha.
            width = int(max(width, fm.horizontalAdvance(text) + 6))
            if (getattr(item, "role", "") != "dialogue" and len(text.split()) <= 3 and width > box.width()
                    and st is not None and not getattr(st, "icon_rect", ())):
                # botón o rótulo bajo un icono ("TOP MENU" -> "MENÚ PRINCIPAL"): la traducción, más larga, crece
                # hacia los dos lados y queda centrada donde estaba el original (no se va hacia la izquierda)
                grow = (width - box.width()) / 2
                shift = min(grow, max(0.0, box.x() - left_limit))
                box = QRectF(box.x() - shift, box.y(), box.width(), box.height())
            excess = box.x() + width - max(right_limit, box.right())
            if excess > 0:
                shift = min(excess, max(0.0, box.x() - left_limit))
                box = box.translated(-shift, 0)
            br = fm.boundingRect(QRect(0, 0, width, 100000), Qt.TextSingleLine, text)
            self._draw_patch(p, box, width, br, px, font, text, bg, fg, single=True)
            return
        px, font, br = start_px, None, None
        while True:
            font = self._font_px(px)
            br = QFontMetrics(font).boundingRect(QRect(0, 0, width, 100000), Qt.TextWordWrap, text)
            if br.height() <= box.height() * 1.1 or px <= 11:
                break
            px -= 1
        if br.height() > box.height() * 1.1:   # aún no cabe: se ensancha hacia la derecha
            width = int(min(max(width, self.width() - box.x() - 8), width * 1.6))
            br = QFontMetrics(font).boundingRect(QRect(0, 0, width, 100000), Qt.TextWordWrap, text)

        self._draw_patch(p, box, width, br, px, font, text, bg, fg)

    def _paint_rotated(self, p: QPainter, box: QRectF, text: str, st, bg: QColor, fg: QColor, dpr: float) -> None:
        """Texto girado (un título en diagonal): la traducción va en la misma dirección y en el mismo sitio, con
        la letra del alto de la del juego. El fondo: el del juego sin letras si lo hay; si no, una placa girada."""
        length, thick = (v / dpr for v in st.rot_size)
        # que quepa en el sitio del original (el lomo de un libro no se puede ensanchar): primero letra algo más
        # pequeña y, si aún no cabe, más estrecha
        px = max(9, int(thick * 0.75))
        floor = max(9, int(thick * 0.45))
        while px > floor and QFontMetrics(self._font_px(px)).horizontalAdvance(text) > length:
            px -= 1
        font = self._font_px(px)
        adv = QFontMetrics(font).horizontalAdvance(text) + 2
        squeeze = min(1.0, length / adv) if adv > 0 else 1.0
        squeeze = max(0.55, squeeze)
        width = max(length, adv * squeeze)
        plate = getattr(self, "_plate", None)
        if plate is not None:
            qimg, where, _busy = plate
            p.drawImage(where, qimg)
        p.save()
        p.translate(box.center())
        p.rotate(st.angle)
        r = QRectF(-width / 2, -thick / 2, width, thick)
        if plate is None:
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r.adjusted(-4, -2, 4, 2), 4, 4)
        if squeeze < 1.0:
            p.scale(squeeze, 1.0)
            r = QRectF(r.x() / squeeze, r.y(), r.width() / squeeze, r.height())
        p.setFont(font)
        chars = getattr(self, "_chars", None)
        shown = text if chars is None else text[:chars]
        shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
        p.setPen(shadow)
        p.drawText(r.translated(1, 1), Qt.AlignCenter | Qt.TextSingleLine, shown)
        p.setPen(fg)
        p.drawText(r, Qt.AlignCenter | Qt.TextSingleLine, shown)
        p.restore()

    # ------------------------------------------------- iconos de tecla dentro de la frase
    @staticmethod
    def _inline_tokens(text: str, n_icons: int) -> list[tuple]:
        """Palabras e iconos en orden, con el tramo resaltado al que pertenece cada palabra (-1 = ninguno):
        «usar [Q] y {sigue}» -> ("t","usar ",-1), ("i",0,-1), ("t"," ",-1), ("t","y ",-1), ("t","sigue",0)."""
        parts: list[tuple] = []
        pos = idx = 0
        span, spans = -1, 0
        for m in _INLINE_MARK.finditer(text):
            tok = m.group()
            if tok.startswith("[") and idx >= n_icons:
                continue  # marcador de más (o sin imagen del icono): se queda como texto
            if m.start() > pos:
                parts.append(("t", text[pos:m.start()], span))
            if tok == "{":
                span, spans = spans, spans + 1
            elif tok == "}":
                span = -1
            else:
                parts.append(("i", idx, span))
                idx += 1
            pos = m.end()
        if pos < len(text):
            parts.append(("t", text[pos:], span))
        while idx < n_icons:  # el traductor perdió el marcador: el icono, al final
            parts += [("t", " ", -1), ("i", idx, -1)]
            idx += 1
        tokens: list[tuple] = []
        for kind, v, hl in parts:
            if kind == "i":
                tokens.append((kind, v, hl))
            else:
                tokens += [("t", w, hl) for w in re.findall(r"\S+\s*|\s+", v)]
        return tokens

    def _inline_layout(self, tokens, imgs, px: int, width: float, icon_h: float):
        font = self._font_px(px)
        fm = QFontMetrics(font)
        ih = min(icon_h, fm.height() * 1.1) if icon_h else fm.height()
        lines: list[list] = [[]]
        x = 0.0
        for kind, v, hl in tokens:
            if kind == "i":
                arr = imgs[v]
                w = ih * arr.shape[1] / max(1, arr.shape[0])
            else:
                w = fm.horizontalAdvance(v)
            # una palabra no se separa de lo que lleva pegado ("{información}," -> "información" + ",")
            glued = kind == "t" and lines[-1] and lines[-1][-1][0] == "t" and not lines[-1][-1][1][-1:].isspace()
            if lines[-1] and x + w > width and not (kind == "t" and not v.strip()) and not glued:
                lines.append([])
                x = 0.0
            if not lines[-1] and kind == "t" and not v.strip():
                continue  # sin espacios al principio de la línea
            lines[-1].append((kind, v, w, hl))
            x += w
        widest = max((sum(t[2] for t in ln) for ln in lines), default=0.0)
        return font, fm, ih, lines, widest

    def _paint_inline(self, p: QPainter, box: QRectF, text: str, st, start_px: int, bg: QColor, fg: QColor,
                      right_limit: float, dpr: float, room: float = 0.0) -> None:
        """Frase con iconos de tecla dentro ("Pulsa [Q] para…") o con palabras de otro color: una sola letra para
        toda la frase, los iconos dibujados en su sitio dentro de la traducción y las palabras {resaltadas} con
        su color."""
        imgs = list(getattr(st, "inline_imgs", None) or [])
        tokens = self._inline_tokens(text, len(imgs))
        colors = [QColor(*c) for c in (getattr(st, "highlights", None) or [])]
        single = st.lines <= 1
        width = max(box.width(), right_limit - box.x()) if single else max(box.width(), 60.0)
        icon_h = max(r[3] for r in st.inline_rects) / dpr if imgs and st.inline_rects else 0.0
        min_px = max(9, int(start_px * 0.65))
        chosen = None
        for px in range(int(start_px), min_px - 1, -1):
            got = self._inline_layout(tokens, imgs, px, width, icon_h)
            font, fm, ih, lines, widest = got
            chosen = (px, got)
            fits = len(lines) == 1 if single else len(lines) * fm.lineSpacing() <= box.height() * 1.1 + 1
            if fits and (not single or widest <= max(room, box.width() * 1.12) or px <= start_px * 0.75):
                break
        px, (font, fm, ih, lines, widest) = chosen
        total_h = len(lines) * fm.lineSpacing()
        target = QRectF(box.x(), box.y(), max(box.width(), widest + 4), max(box.height(), total_h))
        plate = self._plate
        if plate is not None:
            qimg, where, _busy = plate
            p.drawImage(where, qimg)
        else:
            pad = max(4.0, px * 0.3)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(target.adjusted(-pad, -pad * 0.3, pad, pad * 0.3), 5, 5)
        top = box.y() + (box.height() - total_h) / 2 if single else box.y()
        chars = getattr(self, "_chars", None)
        left = len(text) + len(imgs) if chars is None else chars
        shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
        off = max(1.0, px / 22)
        p.setFont(font)
        for n, line in enumerate(lines):
            base = top + n * fm.lineSpacing() + fm.ascent()
            x = box.x()
            for kind, v, w, hl in line:
                if left <= 0:
                    return
                if kind == "i":
                    arr = imgs[v]
                    img = QImage(arr.data, arr.shape[1], arr.shape[0], int(arr.strides[0]), QImage.Format_BGR888)
                    p.drawImage(QRectF(x, base - fm.ascent() + (fm.height() - ih) / 2, w, ih), img)
                    left -= 1
                else:
                    piece = v[:left]
                    p.setPen(shadow)
                    p.drawText(QPointF(x + off, base + off), piece)
                    p.setPen(colors[min(hl, len(colors) - 1)] if hl >= 0 and colors else fg)
                    p.drawText(QPointF(x, base), piece)
                    left -= len(v)
                x += w

    def _plate_for(self, item: TranslatedItem):
        """Fondo del juego sin las letras (QImage y dónde dibujarlo), si hay y el texto no se ha movido."""
        st = item.style
        if (st is None or getattr(st, "plate", None) is None or not self.cfg.match_game_style
                or not getattr(self.cfg, "natural_background", True)):
            return None
        ax, ay = st.plate_anchor
        dx, dy = item.rect[0] - ax, item.rect[1] - ay
        live = self._live_plates.get(item.key)
        if abs(dx) > 4 or abs(dy) > 4:
            # El texto se ha movido. Si lo sigue el rastreador, el fondo limpio va con él (el rastreador lo
            # rehace en cada fotograma en la posición nueva si el de debajo cambia); si no, ese trozo de fondo
            # ya no es el de debajo.
            e = self.entries.get(item.key)
            if e is None or time.monotonic() - e.tracked_at > 1.0:
                return None
        source = st.plate
        if live is not None and time.monotonic() - live[1] < 0.3 and live[0].shape == st.plate.shape:
            source = live[0]  # el fondo se está animando: el de este fotograma
        img = self._plate_cache.get(id(source))
        if img is None or img[0] is not source:
            arr = source
            h, w = arr.shape[:2]
            qimg = QImage(arr.data, w, h, int(arr.strides[0]), QImage.Format_BGR888)
            if len(self._plate_cache) > 64:
                self._plate_cache.clear()
            img = (arr, qimg)  # se guarda el array: QImage no copia los datos
            self._plate_cache[id(source)] = img
        px, py, pw, ph = st.plate_rect
        return img[1], self._to_local((px + dx, py + dy, pw, ph)), float(getattr(st, "plate_busy", 0.0))

    def _room(self, item, box: QRectF) -> float:
        """Ancho que puede ocupar una traducción de una línea antes de encoger la letra."""
        wide = self.width() - 2 * box.x() if getattr(item, "role", "") == "dialogue" else 0.0
        return max(box.width() * 1.12, wide)

    def _fit_two_lines(self, text: str, cap: float, box_h: float, start_px: int):
        """Tamaño de letra más grande con el que el texto cabe en `cap` de ancho y, como mucho, dos líneas
        que no se salgan mucho del alto del botón. None si ni así cabe."""
        words = text.split()
        for px in range(int(start_px), 8, -1):
            font = self._font_px(px)
            fm = QFontMetrics(font)
            if max(fm.horizontalAdvance(w) for w in words) > cap:
                continue  # una palabra sola no cabe: se partiría por la mitad
            br = fm.boundingRect(QRect(0, 0, int(cap), 100000), Qt.TextWordWrap, text)
            lines = round(br.height() / max(1, fm.lineSpacing()))
            if lines <= 2 and br.height() <= box_h * 1.35:
                return px, font, br
        return None

    def _draw_patch(self, p: QPainter, box: QRectF, width: int, br: QRect, px: int, font: QFont, text: str,
                    bg: QColor, fg: QColor, single: bool = False) -> None:
        target = QRectF(box.x(), box.y(), width, max(box.height(), br.height()))
        if target.right() > self.width():
            target.moveRight(self.width() - 2)
        if target.bottom() > self.height():
            target.moveBottom(self.height() - 2)
        pad = max(4.0, px * 0.3)
        plate = getattr(self, "_plate", None)
        if plate is not None:
            # Fondo natural: el del propio juego con las letras borradas (no se nota ningún recuadro)
            qimg, where, busy = plate
            p.drawImage(where, qimg)
            if busy > 12:
                self._outline(p, target, font, text, single, fg)  # fondo con mucho dibujo: contorno
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(target.adjusted(-pad, -pad * 0.3, pad, pad * 0.3), 5, 5)
        p.setFont(font)
        flags = (Qt.TextSingleLine if single else Qt.TextWordWrap) | Qt.AlignLeft | Qt.AlignTop
        chars = getattr(self, "_chars", None)
        if chars is not None and chars < len(text):
            # Se está "escribiendo": el parche ya tiene su tamaño final y las letras van apareciendo
            shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
            off = max(1.0, px / 22)
            self._draw_partial(p, target.translated(off, off), font, text, chars, single, shadow)
            self._draw_partial(p, target, font, text, chars, single, fg)
            return
        shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
        p.setPen(shadow)
        p.drawText(target.translated(max(1.0, px / 22), max(1.0, px / 22)), flags, text)
        p.setPen(fg)
        p.drawText(target, flags, text)

    def _outline(self, p: QPainter, target: QRectF, font: QFont, text: str, single: bool, fg: QColor) -> None:
        """Contorno fino del color contrario a la letra, para que se lea sobre un fondo con dibujo."""
        ring = QColor(0, 0, 0, 170) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 170)
        flags = (Qt.TextSingleLine if single else Qt.TextWordWrap) | Qt.AlignLeft | Qt.AlignTop
        chars = getattr(self, "_chars", None)
        shown = text if chars is None or chars >= len(text) else None
        for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if shown is not None:
                p.setFont(font)
                p.setPen(ring)
                p.drawText(target.translated(ox, oy), flags, shown)
            else:
                self._draw_partial(p, target.translated(ox, oy), font, text, chars, single, ring)

    @staticmethod
    def _draw_partial(p: QPainter, target: QRectF, font: QFont, text: str, chars: int, single: bool,
                      color: QColor) -> None:
        """Dibuja solo las primeras `chars` letras, pero con los saltos de línea del texto completo
        (así las palabras no cambian de línea mientras se escriben)."""
        layout = QTextLayout(text, font)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.NoWrap if single else QTextOption.WordWrap)
        layout.setTextOption(opt)
        layout.beginLayout()
        y = 0.0
        lines = []
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(target.width() if not single else 100000)
            line.setPosition(QPointF(0, y))
            y += line.height()
            lines.append((line.textStart(), line.textLength(), line.y(), line.ascent()))
        layout.endLayout()
        p.setFont(font)
        p.setPen(color)
        for start, length, ly, ascent in lines:
            if start >= chars:
                break
            piece = text[start:min(start + length, chars)].rstrip("\n")
            p.drawText(QPointF(target.x(), target.y() + ly + ascent), piece)

    def _font_px(self, px: int) -> QFont:
        m = getattr(self, "_match", None)
        if m is not None:
            f = QFont(m.family)
            f.setPixelSize(max(8, int(px)))
            f.setBold(m.bold)
            if abs(m.spacing - 100.0) > 1.0:
                f.setLetterSpacing(QFont.PercentageSpacing, m.spacing)
            return f
        f = QFont(self.cfg.font_family)
        f.setPixelSize(max(8, int(px)))
        f.setWeight(QFont.Medium)
        return f




_PLATE_MEAN: dict[int, tuple] = {}   # id del fondo -> (fondo, color medio)


def _readable_on_plate(fg: QColor, st) -> QColor:
    """Con el fondo natural (el del juego sin letras) debajo, el color de las letras tiene que leerse sobre ESE
    fondo, no sobre el color de fondo que se midió (en una barra semitransparente o con degradado, medir mal el
    fondo dejaba letras negras sobre azul oscuro, invisibles)."""
    plate = getattr(st, "plate", None)
    if plate is None:
        return fg
    mean = _PLATE_MEAN.get(id(plate))
    if mean is None or mean[0] is not plate:
        try:   # (se calcula una vez por fondo: con muchas traducciones, hacerlo en cada imagen costaba 0,2 s)
            sub = plate[::2, ::2] if plate.shape[0] > 8 and plate.shape[1] > 8 else plate
            b, g, r = (float(v) for v in sub.reshape(-1, sub.shape[-1])[:, :3].mean(axis=0))
        except Exception:
            return fg
        if len(_PLATE_MEAN) > 512:
            _PLATE_MEAN.clear()
        mean = _PLATE_MEAN[id(plate)] = (plate, (r, g, b))
    r, g, b = mean[1]
    under = QColor(int(r), int(g), int(b))
    if _legible(under, fg):
        return fg
    return QColor("white") if under.lightnessF() < 0.55 else QColor("black")


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """Parte del rectángulo pequeño que cubre el grande (1 = uno está dentro del otro)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    iw = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0, min(ay + ah, by + bh) - max(ay, by))
    small = min(aw * ah, bw * bh)
    return iw * ih / small if small > 0 else 0.0


def _grows(old: str, new: str) -> bool:
    """El texto nuevo es el viejo con más letras al final (efecto máquina de escribir)."""
    from ..fan.pack import normalize_key

    a, b = normalize_key(old), normalize_key(new)
    return len(b) > len(a) >= 2 and b.startswith(a[:-2] if len(a) > 4 else a)


def _legible(bg: QColor, fg: QColor) -> bool:
    """¿Se leen estas letras sobre ese fondo? Por contraste de luz o, si son de un color vivo (rosa, rojo,
    azul), por contraste de color: el rosa sobre gris oscuro tiene poco contraste de luz y se lee bien."""
    if _contrast(bg, fg) >= 3.0:
        return True
    dist = ((fg.red() - bg.red()) ** 2 + (fg.green() - bg.green()) ** 2 + (fg.blue() - bg.blue()) ** 2) ** 0.5
    chroma = max(fg.red(), fg.green(), fg.blue()) - min(fg.red(), fg.green(), fg.blue())
    return dist >= 110 and chroma >= 80


def _different(a: str, b: str) -> bool:
    """¿Son claramente textos distintos? (no una lectura algo distinta del mismo, ni el mismo a medio escribir)"""
    pa, pb = _plain(a).lower(), _plain(b).lower()
    if len(pb) < 4 or _grows(a, b) or pa.startswith(pb[: max(4, len(pb) // 2)]):
        return False
    from difflib import SequenceMatcher

    return SequenceMatcher(None, pa, pb).ratio() < 0.5


def _part_of(a: str, b: str) -> bool:
    """¿Uno de los dos textos es un trozo del otro? (el OCR agrupó las líneas de otra forma)"""
    norm = lambda t: " ".join("".join(ch if ch.isalnum() else " " for ch in _plain(t).casefold()).split())  # noqa
    na, nb = norm(a), norm(b)
    return min(len(na), len(nb)) >= 8 and (na in nb or nb in na)


def _similar(a: str, b: str) -> bool:
    from difflib import SequenceMatcher

    return SequenceMatcher(None, a, b).ratio() >= 0.75


def _same_text(a: str, b: str) -> bool:
    norm = lambda t: "".join(ch for ch in t.casefold() if ch.isalnum())  # noqa: E731
    return norm(a) == norm(b)


def _luminance(c: QColor) -> float:
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.redF()) + 0.7152 * ch(c.greenF()) + 0.0722 * ch(c.blueF())


def _contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
