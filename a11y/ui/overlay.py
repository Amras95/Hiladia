"""Overlays que se dibujan encima del juego.

- No reciben clics ni foco (WS_EX_TRANSPARENT + WS_EX_NOACTIVATE): el juego sigue
  recibiendo todo el ratón y el teclado.
- Se excluyen de la captura (WDA_EXCLUDEFROMCAPTURE): el OCR nunca se lee a sí
  mismo y tampoco aparecen en streams o grabaciones.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..config import OverlayConfig
from ..layers.translation import StepResult, TranslatedItem
from ..platform import IS_WINDOWS, win32
from .common import ACCENT, physical_to_logical

log = logging.getLogger(__name__)

_FLAGS = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
          | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)


KEEP_ALIVE_SECONDS = 2.5  # máximo que una traducción sigue puesta mientras el texto de debajo está cambiando


@dataclass
class _Entry:
    item: TranslatedItem
    first_seen: float
    last_seen: float
    tracked_at: float = 0.0  # última vez que el rastreador lo movió
    confirmed: float = 0.0   # última vez que el OCR leyó exactamente este texto

    def __post_init__(self):
        self.confirmed = self.confirmed or self.last_seen


class OverlayBase(QWidget):
    capture_excluded = Signal(bool)

    def __init__(self, cfg: OverlayConfig, persist_seconds: float):
        super().__init__(None, _FLAGS)
        self.cfg = cfg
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
        self._expire = QTimer(self, interval=250, timeout=self._expire_entries)
        self._expire.start()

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
        text = "✓ Ariadna Guide se ve encima del juego"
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
        for it in result.items:
            if it.translation is None:
                if it.stuck:
                    continue  # el traductor no supo traducirlo: no hay nada que esperar
                # Aún sin traducir: si en ese mismo sitio ya hay una traducción de un texto casi igual
                # (el OCR leyó una letra distinta), se mantiene en pantalla en vez de quitarla.
                # Solo un rato: si el texto de debajo ya es otro, la traducción vieja no puede quedarse.
                for e in self.entries.values():
                    if (now - e.confirmed < KEEP_ALIVE_SECONDS and _overlap(e.item.rect, it.rect) > 0.6
                            and (_similar(e.item.key, it.key) or _grows(e.item.key, it.key))):
                        e.last_seen = now
                continue
            if _same_text(it.translation, it.original):
                continue  # la traducción es igual ("No", "Fender"): no hace falta taparlo
            e = self.entries.get(it.key)
            if e is None:
                # Sustituye a la traducción anterior que ocupaba el mismo sitio (evita parches apilados)
                # (también el de un trozo de la misma frase que se estaba escribiendo y queda dentro)
                for k in [k for k, o in self.entries.items() if _overlap(o.item.rect, it.rect) > 0.6]:
                    del self.entries[k]
                self.entries[it.key] = _Entry(it, now, now)
            else:
                if now - e.tracked_at < 1.0 and e.item.rect[2:] == it.rect[2:]:
                    # el rastreador sabe dónde está AHORA; la lectura del OCR es de hace un momento
                    it = replace(it, rect=e.item.rect)
                e.item, e.last_seen, e.confirmed = it, now, now
        self.update()

    def apply_moves(self, moves: dict) -> None:
        """El rastreador encontró textos desplazados: los parches se mueven con ellos."""
        now = time.monotonic()
        changed = False
        for key, rect in moves.items():
            e = self.entries.get(key)
            if e is not None and e.item.rect != rect:
                e.item = replace(e.item, rect=tuple(rect))
                e.last_seen = e.tracked_at = now
                changed = True
        if changed:
            self.update()

    def clear(self) -> None:
        self.entries.clear()
        self.update()

    def _expire_entries(self) -> None:
        now = time.monotonic()
        old = [k for k, e in self.entries.items() if now - e.last_seen > self.persist]
        for k in old:
            del self.entries[k]
        if old:
            self.update()

    def apply_style(self, cfg: OverlayConfig) -> None:
        self.cfg = cfg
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
            tr = e.item.translation or ""
            h_tr = fm_main.boundingRect(QRect(0, 0, w, 100000), Qt.TextWordWrap, tr).height()
            h_or = (fm_orig.boundingRect(QRect(0, 0, w, 100000), Qt.TextWordWrap, e.item.original).height()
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
                p.drawText(QRect(pad, y, w, h_or), Qt.TextWordWrap, e.item.original)
                y += h_or + 4
            p.setFont(f_main)
            p.setPen(text_color)
            p.drawText(QRect(pad, y, w, h_tr), Qt.TextWordWrap, e.item.translation or "")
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
        testing = time.monotonic() <= self._test_until
        if not self.entries and not testing:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        dpr = self.devicePixelRatioF() or 1.0
        items = [e.item for e in self.entries.values()]
        boxes = [self._to_local(it.rect) for it in items]
        for it, box in zip(items, boxes):
            row = [b for b in boxes if b is not box
                   and min(b.bottom(), box.bottom()) - max(b.y(), box.y()) > 0.4 * min(b.height(), box.height())]
            # límite derecho: el siguiente texto de la misma fila (para no pisar botones vecinos)
            right = [b.x() - max(8.0, b.height() * 1.1) for b in row if b.x() > box.x()]  # sitio para iconos
            # límite izquierdo: el texto anterior de la fila (si hay que ensanchar, se gana sitio por ahí)
            left = [b.right() + 8.0 for b in row if b.x() < box.x()]
            self._paint_item(p, it, dpr, min(right + [self.width() - 4.0]), max(left + [4.0]))
        self._paint_test(p)
        p.end()

    def _paint_item(self, p: QPainter, item: TranslatedItem, dpr: float, right_limit: float,
                    left_limit: float = 4.0) -> None:
        box = self._to_local(item.rect)
        text = item.translation or ""
        st = item.style
        if self.cfg.match_game_style and st is not None:
            bg = QColor(*st.bg)                      # opaco: tiene que tapar el texto original
            fg = QColor(*st.fg)
            if _contrast(bg, fg) < 3.0:
                fg = QColor("white") if bg.lightnessF() < 0.5 else QColor("black")
            start_px = max(11, int(st.line_h / dpr * 0.8))  # misma altura que las letras del juego
        else:
            bg = self._bg()
            bg.setAlphaF(max(0.92, bg.alphaF()))
            fg = QColor(self.cfg.text_color)
            start_px = max(11, int(self.cfg.font_size * 96 / 72))

        width = int(max(box.width(), 60))
        single = st is not None and st.lines <= 1 and "\n" not in text
        if single:
            # Etiquetas de una línea ("Options" -> "Opciones"): no partir; reducir un poco y, si no, ensanchar
            cap = max(box.width(), right_limit - box.x())
            min_px = max(9, int(start_px * 0.65))   # más pequeño ya no se lee bien
            px = start_px
            while px > min_px and (QFontMetrics(self._font_px(px)).horizontalAdvance(text) > cap
                                   or (px > start_px * 0.75 and
                                       QFontMetrics(self._font_px(px)).horizontalAdvance(text) > box.width() * 1.12)):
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
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(target.adjusted(-pad, -pad * 0.3, pad, pad * 0.3), 5, 5)
        p.setFont(font)
        flags = (Qt.TextSingleLine if single else Qt.TextWordWrap) | Qt.AlignLeft | Qt.AlignTop
        shadow = QColor(0, 0, 0, 150) if fg.lightnessF() > 0.5 else QColor(255, 255, 255, 110)
        p.setPen(shadow)
        p.drawText(target.translated(max(1.0, px / 22), max(1.0, px / 22)), flags, text)
        p.setPen(fg)
        p.drawText(target, flags, text)

    def _font_px(self, px: int) -> QFont:
        f = QFont(self.cfg.font_family)
        f.setPixelSize(max(8, int(px)))
        f.setWeight(QFont.Medium)
        return f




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
