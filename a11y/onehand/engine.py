"""Motor de la capa 3: recibe lo que pulsa el jugador y dice qué bloquear y qué enviar al juego.

No sabe nada de Windows: se le da la hora en cada llamada (segundos), así que se prueba entero sin teclado.

Reglas que no se pueden romper:
- Una pulsación, una acción. Mantener la tecla no la repite: como mucho la alarga hasta soltarla (andar, girar).
- Todo lo que se pulsa se suelta (`release_all`): al pausar, perder el foco o parar.
- Si se bloqueó el «pulsar» de una tecla, se bloquea su «soltar», aunque entre medias haya cambiado el estado.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .actions import GROUPS, MENU_KEYS, MOVES, TURNS
from .keys import ALT_KEYS, CTRL_KEYS, ENTER, ESC, NUM_ENTER, WHEEL, WINDOWS_KEYS
from .profile import Profile

ACTIVE, PAUSED, CHAT, WAITING, STOPPED = "active", "paused", "chat", "waiting", "stopped"
TAP = 0.06            # lo que dura una acción elegida en la lista
LONG_TAP = 0.1        # en «un toque para cada cosa»: algunos juegos antiguos miran el teclado pocas veces por segundo
TURN_TIME = 0.15      # un paso de cámara se reparte en este tiempo para que no sea un salto
RAMP = 0.5            # al mantener, el giro empieza suave (para apuntar) y coge velocidad en este tiempo
RAMP_FROM = 0.4
HOLD = 0.35           # a partir de aquí, la tecla de avanzar se está manteniendo
SHORT_MIDDLE = 0.5    # el botón central abre la lista al soltarlo si no se mantuvo
MIDDLE = "mouse:middle"
GAZE = "gaze"         # hace de tecla para lo que se mantiene con la mirada
_STEER = {"move_left": "turn_left", "move_right": "turn_right"}
_PREV = {"turn_left", "look_up", "move_left", "move_forward", "advance"}
_NEXT = {"turn_right", "look_down", "move_right", "move_back"}


@dataclass(frozen=True)
class KeyOut:
    key: str
    down: bool


@dataclass(frozen=True)
class MoveOut:
    dx: int
    dy: int


@dataclass
class Snapshot:
    state: str = ACTIVE
    layer: int = 0
    walking: bool = False
    toggled: list[str] = field(default_factory=list)
    list_open: bool = False
    list_index: int = 0
    group: int = 0                    # grupo abierto (1 a 4); 0 = ninguno
    menu: bool = False                # modo menú: cada toque de dirección mueve el cursor una vez


@dataclass
class _Turn:
    dx: int
    dy: int
    start: float
    sent: int = 0


class Engine:
    def __init__(self, profile: Profile, focused: bool = True):
        self.p = profile
        self.state = ACTIVE if focused else WAITING
        self._resume = ACTIVE                    # estado al que se vuelve al recuperar el foco
        self.down: set[str] = set()              # teclas físicas pulsadas ahora
        self._blocked: set[str] = set()          # las que el juego no ha visto
        self._held: Counter[str] = Counter()     # teclas enviadas y aún pulsadas (cuántas acciones las piden)
        self._by_key: dict[str, list[str]] = {}  # tecla física -> combinación que mantiene
        self._toggled: list[str] = []
        self._running = False                    # la tecla de correr está enviada (en «Sin esfuerzo», solo mientras se anda)
        self._screen_menu = False                # se ve un menú en la pantalla del juego
        self._pending: dict[str, float] = {}     # pulsaciones que aún pueden ser un roce
        self._last_up: dict[str, float] = {}
        self._accepted: set[str] = set()
        self._releases: list[tuple[float, list[str]]] = []
        self._walk_until: float | None = None    # None = parado; inf = andando seguido
        self._walk_key = ""                      # tecla que se mantiene para andar
        self._walk_start = 0.0
        self._direction = ""                     # dirección en la que se anda hasta otro toque
        self.menu = False
        self._scan_at = 0.0                      # cuándo pasa la lista a la siguiente
        self._turns: list[_Turn] = []
        self._turning: dict[str, tuple[int, int, float, bool]] = {}   # tecla -> dirección, desde cuándo y si empieza suave
        self._turn_right_held = False
        self._remain = [0.0, 0.0]
        self._last_tick: float | None = None
        self._danger: dict[str, float] = {}      # tecla de emergencia -> desde cuándo
        self.layer = 0
        self._layer_locked = False
        self.list_open = False
        self.list_index = 0
        self.group = 0
        self._out: list = []

    # ------------------------------------------------------------ consulta
    @property
    def held(self) -> list[str]:
        return [k for k, n in self._held.items() if n > 0]

    @property
    def busy(self) -> bool:
        """¿Hay algo que depende del tiempo? (para llamar a `tick` más a menudo)"""
        return bool(self._pending or self._releases or self._walk_until is not None or self._turns
                    or self._turning or self._danger or (self.list_open and self.p.scan_ms))

    @property
    def list_items(self) -> list[str]:
        return [*self.p.list_items, "close"]

    def snapshot(self) -> Snapshot:
        return Snapshot(self.state, self.layer, self._walk_until is not None or bool(self._direction), list(self._toggled),
                        self.list_open, self.list_index, self.group, self.menu)

    # ------------------------------------------------------------- entrada
    def on_key(self, k: str, down: bool, now: float) -> tuple[bool, list]:
        """(¿bloquear la pulsación?, qué enviar al juego)"""
        self._out = []
        block = self._press(k, now) if down else self._release(k, now)
        return block, self._take()

    def tick(self, now: float) -> list:
        self._out = []
        dt = 0.0 if self._last_tick is None else max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        if any(now - t >= self.p.emergency_ms / 1000 for t in self._danger.values()):
            self._stop()
            return self._take()
        for t, chord in list(self._releases):
            if now >= t:
                self._releases.remove((t, chord))
                self._up(chord)
        for k, t in list(self._pending.items()):
            if now - t >= self.p.min_press_ms / 1000:
                del self._pending[k]
                self._fire(k, now)
        if self._walk_until is not None and now >= self._walk_until and not self._walk_key:
            self._stop_walk()
        if self.list_open and self.p.scan_ms and now >= self._scan_at:
            self._move_list(1)
            self._scan_at = now + self.p.scan_ms / 1000
        self._tick_turns(now, dt)
        return self._take()

    def set_focus(self, focused: bool) -> list:
        self._out = []
        if self.state == STOPPED:
            return []
        if not focused and self.state != WAITING:
            self._resume = PAUSED if self.state == PAUSED else ACTIVE
            self._release_all()
            self.state = WAITING
        elif focused and self.state == WAITING:
            self.state = self._resume
        return self._take()

    def stop(self) -> list:
        self._out = []
        self._stop()
        return self._take()

    def perform(self, action: str, now: float) -> list:
        """Pide una acción sin tecla (la lista de acciones, la mirada)."""
        self._out = []
        if self.state == ACTIVE:
            self._tap(action, now)
        return self._take()

    def hold_turn(self, action: str, now: float) -> list:
        """Gira la cámara hasta `end_hold` (mientras se mira el botón). Solo los giros: lo demás es un toque."""
        self._out = []
        if self.state == ACTIVE and action in TURNS and GAZE not in self._turning and GAZE not in self._by_key:
            chord = self._game_turn_chord(action)
            if chord:
                self._down(chord)
                self._by_key[GAZE] = chord
            else:
                self._begin_turning()
                self._turning[GAZE] = (*TURNS[action], now, True)
        return self._take()

    def end_hold(self, now: float) -> list:
        self._out = []
        self._let_go(GAZE, now)
        return self._take()

    def release(self) -> list:
        """Suelta todo sin desactivar la capa (al descansar la mirada)."""
        self._out = []
        self._release_all()
        return self._take()

    def set_menu(self, on: bool) -> list:
        """El juego ha abierto o cerrado un menú: se deja de andar y cambia lo que hará el siguiente toque."""
        self._out = []
        self._screen_menu = on
        if not on:
            self._end_toggles()
        if on != self.menu and self.p.directions:        # quien mantiene las teclas no usa el modo menú
            self.menu = on
            self._stop_walk()
            self._stop_direction()
        return self._take()

    def halt(self) -> list:
        """Ha cambiado la pantalla: se deja de andar, o se volvería a cruzar la misma puerta."""
        self._out = []
        self._stop_walk()
        self._stop_direction()
        self._end_toggles()
        return self._take()

    # ----------------------------------------------------- pulsar y soltar
    def _press(self, k: str, now: float) -> bool:
        if k in self.down:                       # repetición automática del teclado
            return k in self._blocked
        if k not in WHEEL:
            self.down.add(k)
        self._blocked.discard(k)
        if self.state in (STOPPED, WAITING):
            return False
        if k == self.p.emergency_key or (self.p.mode == "mouse" and k == MIDDLE):
            self._danger[k] = now
        if k == self.p.pause_key:
            if self.state == PAUSED:
                self.state = ACTIVE
            else:
                self._release_all()
                self.state = PAUSED
            self._blocked.add(k)
            return True
        if self.state == PAUSED:
            return False
        if self.p.chat_pause and k not in self.p.bindings:
            if self.state == CHAT:
                if k in (ENTER, NUM_ENTER, ESC):
                    self.state = ACTIVE
                return False
            if k in (ENTER, NUM_ENTER):
                self._release_all()
                self.state = CHAT
                return False
        if self.state == CHAT:
            return False
        if k == self.p.emergency_key:
            return False
        if self.list_open and self.p.mode == "mouse" and k in WHEEL:
            self._move_list(-1 if k == "mouse:wheel_up" else 1)
            return True
        if self._shortcut_held() or k in WINDOWS_KEYS:   # Ctrl+Alt+T, Alt+Tab… siguen funcionando
            return False
        if k not in self.p.bindings:
            free = k.startswith("mouse:") or k in ALT_KEYS | CTRL_KEYS
            if self.p.ignore_neighbors and not free:
                self._blocked.add(k)
                return True
            return False
        if k not in WHEEL:
            self._blocked.add(k)
        if k == MIDDLE:
            self._accepted.add(k)                # se decide al soltarlo: mantenerlo es la parada de emergencia
            return True
        if now - self._last_up.get(k, -1e9) < self.p.repeat_ms / 1000 and k not in WHEEL:
            return True
        self._accepted.add(k)
        if self.p.min_press_ms and not k.startswith("mouse:"):
            self._pending[k] = now
        else:
            self._fire(k, now)
        return True

    def _release(self, k: str, now: float) -> bool:
        self.down.discard(k)
        since = self._danger.pop(k, None)
        if k not in self._blocked:
            return False
        self._blocked.discard(k)
        if k in self._accepted:
            self._accepted.discard(k)
            self._last_up[k] = now
            if self.state == ACTIVE:
                started = self._pending.pop(k, None)
                if started is not None and now - started >= self.p.min_press_ms / 1000:
                    self._fire(k, now)
                if k == MIDDLE and (since is None or now - since < SHORT_MIDDLE):
                    self._fire(k, now)
            self._let_go(k, now)
        return True

    def _let_go(self, k: str, now: float) -> None:
        self._up(self._by_key.pop(k, []))
        if k == self._walk_key:
            self._walk_key = ""                  # un toque acaba su tramo; si se mantenía, para aquí
            if now >= self._walk_until or (self._walk_until == float("inf") and now - self._walk_start >= HOLD):
                self._stop_walk()
        if k in self._turning:
            del self._turning[k]
            self._end_turning()
        if self.p.layer_mode == "hold" and self.layer and k == self.p.key_for("layer"):
            self.layer = 0

    def _shortcut_held(self) -> bool:
        seen = self.down - self._blocked
        return bool(seen & (ALT_KEYS | WINDOWS_KEYS))

    # ------------------------------------------------------------ acciones
    def _fire(self, k: str, now: float) -> None:
        first, second = self.p.bindings.get(k, ["", ""])
        if self.list_open:
            self._list_key(k, first, now)
            return
        action = second if self.layer else first
        if self.menu:
            action = MENU_KEYS.get(action, action)
        longer = action == "advance" and self.p.hold_extends and self.p.walks_by_steps   # otro toque alarga el tramo
        if (self._walk_until is not None and not self._walk_key and not longer
                and (self.p.any_key_stops or action == "advance")):
            keep = action in TURNS and self.p.turn_without_stop and self._walk_until == float("inf")
            if not keep:
                self._stop_walk()
                if action == "advance":
                    return
        if action == "layer" or (first == "layer" and self.layer):
            self.layer = 1 if self.p.layer_mode == "hold" else 1 - self.layer
            self._layer_locked = False
            return
        if self.layer and self.p.layer_mode == "oneshot":
            if action in TURNS:
                self._layer_locked = True        # la cámara deja puesta la segunda capa
            elif action and not self._layer_locked:
                self.layer = 0
        if action in GROUPS:
            action = self._group_key(GROUPS.index(action))
            if not action:
                return
        elif self.group and action == "list":            # la salida si se abre el grupo que no era
            self.group = 0
            return
        if self.p.steer_walking and action in _STEER and self._going_forward():
            action = _STEER[action]
        self._start(action, k, now)

    def _group_key(self, i: int) -> str:
        """Sin grupo abierto, abre el suyo. Con uno abierto, devuelve la habilidad de ese hueco («» = vacío)."""
        if not self.group:
            self.group = i + 1
            return ""
        action = self.p.groups[self.group - 1]["items"][i]
        if action and not self.p.group_keep_open:
            self.group = 0
        return action

    def _going_forward(self) -> bool:
        chord = self.p.actions["move_forward"].chord
        return bool(chord) and all(self._held[c] > 0 for c in chord)

    def _start(self, action: str, k: str, now: float) -> None:
        """Empieza una acción pedida con una tecla; `_let_go` la termina si es de mantener."""
        if self._directed(action, now):
            return
        if action in TURNS:
            self._turn(action, k, now)
        elif action == "advance":
            self._walk(now)
            if self.p.hold_extends and self._walk_until is not None and k not in WHEEL:
                self._walk_key, self._walk_start = k, now
        elif action == "list":
            self.list_open, self.list_index = True, 0
            self._scan_at = now + self.p.scan_ms / 1000
        elif action in self.p.actions:
            a = self.p.actions[action]
            if a.toggle:
                self._toggle(action)
            elif a.chord and self.p.tap_only:
                self._press_once(a.chord, now)
            elif a.chord:
                self._down(a.chord)
                if k in WHEEL:
                    self._releases.append((now + TAP, a.chord))
                else:
                    self._by_key[k] = a.chord

    def _directed(self, action: str, now: float) -> bool:
        """Andar en cuatro direcciones y modo menú. Cualquier otra acción, menos girar, detiene la dirección."""
        if action == "menu_mode":
            self.menu = not self.menu
            self._stop_walk()
            self._stop_direction()
            return True
        if action not in MOVES or not (self.p.directions or self.menu):
            if action not in TURNS and not self._runs_walking(action):
                self._stop_direction()
            if action in MOVES:
                self._stop_walk()
            return False
        chord, same = self.p.actions[action].chord, action == self._direction
        self._stop_walk()
        self._stop_direction()
        if self.menu:
            self._press_once(chord, now)
        elif chord and not same:
            self._direction = action
            self._down(chord)
        return True

    def _stop_direction(self) -> None:
        if self._direction:
            self._up(self.p.actions[self._direction].chord)
            self._direction = ""
            self._let_go_running()

    def _press_once(self, chord: list[str], now: float) -> None:
        self._down(chord)
        self._releases.append((now + LONG_TAP, chord))

    def _tap(self, action: str, now: float) -> None:
        if self.menu:
            action = MENU_KEYS.get(action, action)
        if self._directed(action, now):
            return
        if action in GROUPS and self.p.groups:
            action = self._group_key(GROUPS.index(action))
        if action == "advance":
            self._stop_walk() if self._walk_until is not None else self._walk(now)
        elif action in TURNS:
            self._turn_step(action, now)
        elif action in self.p.actions:
            a = self.p.actions[action]
            if a.toggle:
                self._toggle(action)
            elif a.chord:
                self._down(a.chord)
                self._releases.append((now + TAP, a.chord))

    def _toggle(self, action: str) -> None:
        chord = self.p.actions[action].chord
        if not chord:
            return
        if self._runs_walking(action):           # la tecla la pone `_sync_running`, según se ande o no
            self._toggled.remove(action) if action in self._toggled else self._toggled.append(action)
        elif action in self._toggled:
            self._toggled.remove(action)
            self._up(chord)
        else:
            self._toggled.append(action)
            self._down(chord)

    def _runs_walking(self, action: str) -> bool:
        """Correr solo mantiene su tecla mientras se anda: quieto o en un menú puede ser también la de cancelar."""
        return action == "run" and self.p.template == "effortless" and self.p.actions["run"].toggle

    def _let_go_running(self) -> None:
        if self._running:
            self._running = False
            self._up(self.p.actions["run"].chord)

    def _sync_running(self) -> None:
        moves = [self.p.actions[m].chord for m in MOVES]
        walking = self._direction or self._walk_until is not None or any(c in moves for c in self._by_key.values() if c)
        if not ("run" in self._toggled and walking and not self.menu and not self._screen_menu):
            self._let_go_running()
        elif not self._running and self._runs_walking("run"):
            self._running = True
            self._down(self.p.actions["run"].chord)

    def _end_toggles(self) -> None:
        """Lo que se quedó puesto en un combate (huir) termina con él. Correr se recuerda."""
        for action in [a for a in self._toggled if not self._runs_walking(a)]:
            self._toggle(action)

    # ---------------------------------------------------------------- lista
    def _move_list(self, step: int) -> None:
        self.list_index = (self.list_index + step) % len(self.list_items)

    def _list_key(self, k: str, action: str, now: float) -> None:
        if self.p.mode == "mouse":
            if k == MIDDLE:
                self._use_list(now)
            return
        # con «ir hacia atrás» a mano, avanzar y atrás recorren la lista; con cinco teclas, avanzar la usa
        use = "advance" if self.p.key_for("advance") and not self.p.key_for("move_back") else "interact"
        if action == use or self.p.scan_ms or self._also_uses(action):
            self._use_list(now)
        elif action in _PREV:
            self._move_list(-1)
        elif action in _NEXT:
            self._move_list(1)
        else:
            self.list_open = False

    def _also_uses(self, action: str) -> bool:
        """En «Sin esfuerzo», la tecla de usar elige siempre; si no hay ninguna, elige la propia tecla de la lista."""
        if self.p.template != "effortless":
            return False
        return action == "interact" or (action == "list" and not self.p.key_for("interact") and not self.p.key_for("advance"))

    def _use_list(self, now: float) -> None:
        action = self.list_items[self.list_index]
        if action == "close" or not self.p.list_keep_open:
            self.list_open = False
        if action != "close":
            self._tap(action, now)
        self._scan_at = now + self.p.scan_ms / 1000      # si se queda abierta, la marcada dura su tiempo entero

    # -------------------------------------------------------- andar y girar
    def _walk(self, now: float) -> None:
        chord = self.p.actions["move_forward"].chord
        if chord:
            walking = self._walk_until is not None
            self._walk_until = now + self.p.step_ms / 1000 if self.p.walks_by_steps else float("inf")
            if not walking:
                self._down(chord)

    def _stop_walk(self) -> None:
        if self._walk_until is not None:
            self._walk_until, self._walk_key = None, ""
            self._up(self.p.actions["move_forward"].chord)
            self._let_go_running()

    def _game_turn_chord(self, action: str) -> list[str]:
        a = self.p.actions.get(f"game_{action}")
        return a.chord if a and self.p.turn_method == "keys" else []

    def _turn(self, action: str, k: str, now: float) -> None:
        chord = self._game_turn_chord(action)
        if chord and (self.p.turn_mode == "hold" or self.p.hold_extends or not self.p.single_player):
            self._down(chord)                    # en línea, sin pasos de duración fija
            self._by_key[k] = chord
        elif self.p.turn_mode == "hold":
            self._begin_turning()
            self._turning[k] = (*TURNS[action], now, True)
        else:
            self._turn_step(action, now)
            if self.p.hold_extends and k not in WHEEL:   # tras el paso, sigue hasta soltar la tecla
                self._turning[k] = (*TURNS[action], now + TURN_TIME, False)

    def _turn_step(self, action: str, now: float) -> None:
        chord = self._game_turn_chord(action)
        if chord:
            if self.p.single_player:
                self._down(chord)
                self._releases.append((now + self.p.turn_ms / 1000, chord))
            return
        self._begin_turning()
        dx, dy = TURNS[action]
        self._turns.append(_Turn(dx, dy, now))

    def _begin_turning(self) -> None:
        if self.p.turn_method == "mouse_right" and not self._turn_right_held:
            self._turn_right_held = True
            self._down(["mouse:right"])

    def _end_turning(self) -> None:
        if self._turn_right_held and not self._turns and not self._turning:
            self._turn_right_held = False
            self._up(["mouse:right"])

    def _tick_turns(self, now: float, dt: float) -> None:
        for t in list(self._turns):
            goal = round(self.p.turn_px * min(1.0, (now - t.start) / TURN_TIME))
            if goal > t.sent:
                self._out.append(MoveOut(t.dx * (goal - t.sent), t.dy * (goal - t.sent)))
                t.sent = goal
            if t.sent >= self.p.turn_px:
                self._turns.remove(t)
                self._end_turning()
        if self._turning:
            for dx, dy, since, soft in self._turning.values():
                if now > since:
                    rate = min(1.0, RAMP_FROM + (1 - RAMP_FROM) * (now - since) / RAMP) if soft else 1.0
                    self._remain[0] += dx * rate * self.p.turn_speed * dt
                    self._remain[1] += dy * rate * self.p.turn_speed * dt
            dx, dy = int(self._remain[0]), int(self._remain[1])
            self._remain[0] -= dx
            self._remain[1] -= dy
            if dx or dy:
                self._out.append(MoveOut(dx, dy))

    # -------------------------------------------------------------- salida
    def _down(self, chord: list[str]) -> None:
        for k in chord:
            self._held[k] += 1
            if self._held[k] == 1:
                self._out.append(KeyOut(k, True))

    def _up(self, chord: list[str]) -> None:
        for k in reversed(chord):
            if self._held[k] > 0:
                self._held[k] -= 1
                if self._held[k] == 0:
                    del self._held[k]
                    self._out.append(KeyOut(k, False))

    def _release_all(self) -> None:
        for k in reversed(self.held):
            self._out.append(KeyOut(k, False))
        self._held.clear()
        self._by_key.clear()
        self._toggled.clear()
        self._running = False
        self._pending.clear()
        self._releases.clear()
        self._turns.clear()
        self._turning.clear()
        self._danger.clear()
        self._turn_right_held = False
        self._remain = [0.0, 0.0]
        self._walk_until, self._walk_key, self._direction = None, "", ""
        self.layer, self._layer_locked, self.list_open, self.group = 0, False, False, 0

    def _stop(self) -> None:
        self._release_all()
        self.state = STOPPED

    def _take(self) -> list:
        self._sync_running()
        out, self._out = self._out, []
        return out
