# Capa 3 · Juego a una mano: plan de trabajo

**Objetivo:** primera versión utilizable de la capa 3, salvo la plantilla MMORPG, que se rediseña con grupos de acciones.
**Diseño:** `docs/superpowers/specs/2026-12-23-capa3-juego-a-una-mano-design.md`
**Ejecución:** en esta misma sesión, sin commits hasta que Miguel lo pida.

## Restricciones

- No tocar `a11y/layers/translation.py` ni `a11y/ocr/`. `APP_ID` no cambia.
- El motor no importa Windows ni Qt. No se registra ninguna tecla en `app.log`.
- Una pulsación, una acción: una combinación son modificadores y una sola tecla.
- Tests: `D:\Proyectos\Ariadna_Guide\.venv\Scripts\python.exe -m pytest -q`

## Tareas

1. **Datos.** `a11y/onehand/keys.py` (identificador de tecla por posición física), `actions.py` (`Action`, `valid_chord`),
   `profile.py` (`Profile`, `ProfileStore.load/save`, validación, copia si está dañado), `templates.py`
   (`reduced()`, `general(hand, mode)`). Test: `tests/test_onehand_profile.py`.
2. **Motor.** `engine.py`: `Engine(profile)`, `on_key(key, down, now) -> (bloquear, salidas)`, `tick(now)`, `set_focus`,
   `stop`, `snapshot`. Salidas: `KeyOut(key, down)` y `MoveOut(dx, dy)`. Test: `tests/test_onehand_engine.py`.
3. **Antitrampas y guía.** `anticheat.py`: `match_names`, `scan_folder`, `game_root`; `guide.py`: `guide_rows`, `HINTS`.
   Test: `tests/test_onehand_guide.py`.
4. **Windows.** `a11y/platform/input_remap.py`: proceso con ganchos, `RemapProcess`, nombres de teclas, permisos y procesos.
   `multiprocessing.freeze_support()` en `a11y/__main__.py`. Prueba real con una ventana propia.
5. **Interfaz.** `a11y/ui/onehand_section.py`, `onehand_dialogs.py`, `onehand_panel.py`; enganche mínimo en `main_window.py`,
   `config.py` y `layers/__init__.py`. Test: `tests/test_onehand_ui.py`.
6. **README y batería completa.**

## Casos que más daño harían (cada uno con su test)

- Se pausa o cambia el foco con una tecla pulsada: nada queda apretado y su «soltar» tampoco llega suelto al juego.
- Dos teclas envían la misma tecla del juego: soltar una no corta la otra.
- Mantener una tecla apretada: la repetición del teclado no repite la acción.
- `Ctrl+Alt+letra` sigue funcionando aunque la letra esté asignada.
- Parada de emergencia mientras anda, con la lista abierta o en la segunda capa.
