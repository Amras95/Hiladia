# Modo «Sin esfuerzo» (0.28.0): plan

> **Para quien lo ejecute:** usar superpowers:executing-plans, tarea a tarea, con los tests primero.

**Objetivo:** describir a la persona una vez y jugar sin mantener teclas, poniendo a mano las teclas del juego.

**Arquitectura:** `person.py` guarda qué teclas son cómodas; `layout.py` las reparte con reglas y devuelve un `Profile` normal;
el motor gana andar en cuatro direcciones, modo menú y lista que avanza sola. Nada de eso depende de Windows ni de Qt.

**Diseño:** [2026-12-24-capa3-ia-adapta-controles-design.md](../specs/2026-12-24-capa3-ia-adapta-controles-design.md),
pasos 1 y 2 de su sección 12. La lectura con IA, la prueba guiada, los permisos y compartir tendrán su propio plan.

## Condiciones generales
- Una pulsación, una acción. Todo lo que se pulsa se suelta.
- El bloqueo por antitrampas no cambia.
- El perfil de la persona no sale del PC ni se escribe en el registro. Tampoco las teclas pulsadas.
- No se tocan `a11y/layers/translation.py`, `a11y/ocr/` ni `APP_ID`.
- Textos en español sencillo. Los perfiles guardados se siguen abriendo igual.
- Tests: `D:\Proyectos\Ariadna_Guide\.venv\Scripts\python.exe -m pytest -q`. Commit solo cuando Miguel lo pida.

## Qué puede fallar y nadie habría probado
1. Se entra en combate andando: la dirección mantenida mueve el cursor. → Tarea 2
2. Se pierde el foco o se pausa andando en una dirección: nada queda pulsado. → Tarea 2
3. Alguien elige una sola tecla. → Tareas 3 y 4
4. Una tecla cómoda coincide con la de pausa o la de emergencia. → Tarea 4
5. `persona.json` está dañado o es de una versión futura. → Tarea 3

---

### Tarea 1: teclado numérico
**Archivos:** `a11y/onehand/keys.py`, `tests/test_onehand_profile.py`

- [ ] Test: `label(key("8 num.")) == "8 num."`; lo mismo con `0`-`9`, `+ num.`, `- num.`, `* num.`, `/ num.` y `. num.`;
  `key("8 num.") != key("8")` y `key("8 num.") != key("Arriba")`.
- [ ] Añadir a `_SCAN`: 7-8-9 = `0x47`-`0x49`, 4-5-6 = `0x4B`-`0x4D`, 1-2-3 = `0x4F`-`0x51`, 0 = `0x52`, `.` = `0x53`,
  `-` = `0x4A`, `+` = `0x4E`, `*` = `0x37`, `/` = `0x135`.

### Tarea 2: cuatro direcciones, modo menú y lista automática
**Archivos:** `a11y/onehand/{profile,actions,engine}.py`, `tests/test_onehand_engine.py`

**Produce:** `Profile.directions: bool = False`, `Profile.scan_ms: int = 0` (0 o 500-10000), acción especial `menu_mode`
(«Modo menú»), `Engine.menu: bool`, `Snapshot.menu: bool`.

- [ ] Tests con `directions=True`:
    - un toque de `move_forward` pulsa su tecla y sigue pulsada al soltar; el segundo la suelta;
    - tocar `move_left` mientras anda hacia delante suelta una y pulsa la otra, nunca las dos a la vez;
    - `interact` mientras anda suelta la dirección **antes** de pulsar la suya;
    - `menu_mode` suelta la dirección; después cada toque de dirección envía pulsar y soltar una sola vez, aunque se mantenga;
    - volver a tocar `menu_mode` recupera el andar;
    - perder el foco, pausar y parar sueltan todo. Al volver, no anda solo.
- [ ] Tests con `scan_ms=1000`: la lista abierta pasa a la siguiente cada segundo sin enviar nada; un toque usa la marcada;
  cerrada no avanza; `busy` es cierto con la lista abierta.
- [ ] Test: con los valores de partida, la batería actual del motor no cambia.
- [ ] Implementar en `_fire`, `_tap`, `tick` y `_release_all`.

### Tarea 3: la persona
**Archivos:** `a11y/onehand/person.py` (nuevo), `tests/test_onehand_person.py` (nuevo)

**Produce:**
- `Person(keys: list[str], hold: str, mouse: str, min_press_ms: int = 80, repeat_ms: int = 300, version: int = 1)`, con `hold`
  y `mouse` en `"no" | "little" | "yes"`;
- `timing(taps: list[tuple[float, float]]) -> tuple[int, int]`, de (pulsar, soltar) a (roce, repetición);
- `load(folder: Path) -> Person | None`, `save(p, folder)`, `delete(folder)`.

- [ ] Tests: ida y vuelta; de una a ocho teclas, sin repetidas ni botones del ratón; archivo dañado apartado con copia y `None`;
  versión futura, `None` sin tocar el archivo.
- [ ] Tests de `timing`: roce = la mitad del toque más corto, entre 0 y 80 ms; repetición = la mitad de la pausa más corta,
  entre 150 y 600 ms; con menos de dos toques, `(80, 300)`.

### Tarea 4: el reparto
**Archivos:** `a11y/onehand/layout.py` (nuevo), `a11y/onehand/templates.py`, `tests/test_onehand_layout.py` (nuevo)

**Consume:** `Person`, `Profile.directions`, `Profile.scan_ms`, `menu_mode`.
**Produce:** `build(person: Person, base: Profile, fixed_camera: bool) -> Profile`, plantilla `"effortless"`
(«Sin esfuerzo (un toque para cada cosa)»).

Orden de las acciones según las teclas:
- cámara libre: `advance`, `turn_left`, `turn_right`, `interact`, `list`, y de la 6.ª a la 8.ª `move_back`, `jump`, `attack`;
- cámara fija: `interact`, `move_forward`, `move_back`, `move_left`, `move_right`, `list`, `menu_mode`, `menu`;
- con tres o más teclas, `list` ocupa la última si no había llegado su turno;
- con una, solo `list`; con dos, la primera acción y `list`. En ambos casos `scan_ms=2000`.

Ajustes: `advance="auto"`, `turn_mode="step"`, `hold_extends=False`, `any_key_stops=False`, `turn_without_stop=True`,
`steer_walking=False`, `ignore_neighbors=True`, y los tiempos de la persona.

- [ ] Tests con una a ocho teclas y las dos cámaras: ninguna tecla repetida; toda acción del orden está en una tecla o en la
  lista; siempre se puede abrir la lista; mirar arriba y abajo están en la lista con cámara libre.
- [ ] Test: recorriendo el motor, mantener cualquier tecla 5 s envía lo mismo que tocarla.
- [ ] Test: si una tecla cómoda es la de pausa, la pausa pasa a `F1`, `F12` o `F11`, la primera libre. `Esc` no se acepta como
  tecla cómoda.
- [ ] Test: se conservan las teclas del juego ya puestas en `base.actions`.

### Tarea 5: ventanas
**Archivos:** `a11y/ui/onehand_setup.py` (nuevo), `a11y/ui/onehand_section.py`, `a11y/ui/onehand_panel.py`,
`tests/test_onehand_ui.py`

- [ ] Asistente «Sobre ti», con las cuatro preguntas de la sección 4 del diseño. Se puede acabar tras la primera tecla y saltar
  los toques. Botones «Repetir» y «Borrar mis datos».
- [ ] La plantilla «Sin esfuerzo» abre el asistente si no hay persona, y muestra «La cámara de este juego: la giro yo · no se
  gira (está fija)».
- [ ] Botón «Teclas del juego…», que pide pulsar una a una las que se usan en el reparto, con «Saltar».
- [ ] El panel dice «ANDANDO», «MODO MENÚ» y la acción marcada de la lista, con texto y no solo con color.
- [ ] Tests: asistente completo y cortado; cambiar de cámara rehace el reparto sin perder las teclas del juego; textos con
  nombre accesible.

### Tarea 6: comprobar y preparar la versión
- [ ] Batería completa y prueba del proceso real: tocar, soltar y perder el foco, sin nada pulsado al final.
- [ ] README y `VERSION = "0.28.0"`.
- [ ] Miguel lo prueba con una mano en Content Warning, sin mantener ninguna tecla.
- [ ] FF7 original, en un PC que lo tenga: andar, abrir el menú y un combate. Si cambiar de modo cansa, se quita el modo menú y
  se pasa a la alternativa de la sección 5 del diseño.
