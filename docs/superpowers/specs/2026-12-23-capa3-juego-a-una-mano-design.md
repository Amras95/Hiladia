# Capa 3 de Hiladia: juego a una mano

Fecha: 2026-12-23 · Estado: **aprobado** · Punto de partida: 0.21.0

Las decisiones marcadas con **(P)** son propuestas mías que Miguel no ha visto antes de este documento.

## 1. Para qué

Que pueda jugar quien solo usa una mano y, sobre todo, quien apenas puede hacer unos pocos movimientos con ella: le cuesta
mantener teclas, llegar a otras, girar la cámara o parar antes de chocar. No basta con acercar las teclas. Hay que
**necesitar menos movimientos y que fallar no castigue**.

**Objetivos**
- Jugar con cinco teclas, elegidas por quien juega.
- Plantillas general y de MMORPG para cada mano, con combinaciones propias.
- Un perfil por juego.
- Modo guía, sin riesgo, y modo reasignar, con aviso.
- Parar siempre, con un gesto o sin hacer nada.
- Que la capa 4 (mirada) pueda usar las mismas acciones sin rehacer la capa 3.

**No entra en esta versión**
- Mandos.
- La capa 4.
- Barrido automático de la lista.
- Compartir perfiles.
- Esquivar paredes: Hiladia no sabe dónde están.

**Sería un fracaso si**
- deja una tecla pulsada sin que nadie la pulse;
- pone en riesgo una cuenta sin avisar;
- hay que saber de teclados para configurarla.

## 2. Límites fijos

1. Una pulsación equivale a una acción. Sin secuencias, repeticiones, retardos ni respuestas a lo que pasa en el juego.
2. Dos acciones tienen duración fija: el **paso de giro** y el **tramo corto** de avance. El tramo solo existe en juegos que
   el usuario marque como «de un jugador». Un juego sin marcar se trata como en línea.
3. Solo actúa con el juego elegido en primer plano.
4. Nunca se oculta: no quita ni falsea la marca de «pulsación enviada por un programa», no instala controladores, no
   inyecta código y no lee la memoria del juego.
5. Con un antitrampas detectado no se puede reasignar, sin botón para saltárselo.
6. Hiladia no pide permisos de administrador. Si el juego los tiene, solo ofrece la guía y explica por qué. **(P)**
7. No se guarda ni se registra qué teclas se pulsan.

## 3. Dos vías

| | Guía (de partida) | Reasignar |
|---|---|---|
| Qué hace | Dice qué tecla poner a cada acción en los ajustes del juego, con casillas para marcar lo hecho | Recibe la tecla pulsada y envía la del juego |
| Riesgo | Ninguno | Depende del juego. Aviso y aceptación la primera vez en cada juego |
| Segunda capa, lista, pasos y alternar | No | Sí |
| Ayudas | Recuerda qué buscar en el juego: alternar en vez de mantener, cámara automática, ayuda de apuntado o de navegación | — |

En modo guía, lo que estaría en la segunda capa se muestra aparte, como «sin sitio cómodo». **(P)**

### Antitrampas

- Se buscan nombres conocidos (Easy Anti-Cheat, BattlEye, Vanguard, EA Javelin, FACEIT…) en la carpeta del juego y entre los
  procesos en marcha. Se comprueba al activar y cada 5 s mientras está activa.
- Cualquier antitrampas conocido en marcha bloquea, aunque sea de otro juego. **(P)**
- Si no se puede comprobar el juego, no se ofrece reasignar. **(P)**
- «No detectado» no significa «seguro», y el aviso lo dice así. En una lista corta de juegos en línea conocidos (WoW, FFXIV…)
  se recomienda la guía sin bloquear. **(P)**

## 4. Plantillas

Cada perfil parte de una plantilla y se puede cambiar entero. Las teclas se guardan por su posición física, así que valen con
cualquier idioma de teclado.

### 4.1 Movilidad reducida (la primera que se hace)

> **Cambio tras la primera prueba de Miguel (23-12-2026).** Con cinco teclas separadas y pasos fijos no se podía mantener una
> tecla, no se miraba arriba ni abajo y la mano no llegaba. De partida ahora son `W` avanzar, `S` atrás, `A`/`D` girar, `R`/`F`
> mirar arriba y abajo, `E` usar y `Q` lista. **Un toque hace un paso y mantener sigue hasta soltar** (se puede quitar). Mientras
> se mantiene avanzar, girar no lo para. Con la lista abierta, avanzar y atrás la recorren y `E` usa la elegida. El asistente deja
> saltarse teclas. Con la mano derecha son `I` `K` `J` `L`, `Y`/`H`, `O` y `U`. Sin «atrás», la lista funciona como en la tabla. La repetición se ignora por debajo de 150 ms.

| Tecla | Qué hace | Con la lista abierta |
|---|---|---|
| Girar a la izquierda | Un paso de cámara | Acción anterior |
| Avanzar | Anda un tramo corto y se para | Usar la elegida |
| Girar a la derecha | Un paso de cámara | Acción siguiente |
| Acción principal | Interactuar o atacar, según el perfil | Cerrar |
| Lista de acciones | Abre la lista | Cerrar |

- **Las teclas se eligen pulsándolas:** «Pulsa la tecla que mejor te salga para avanzar». No se pregunta por la mano. El
  asistente avisa si dos teclas están pegadas, sin impedirlo. Se puede acabar con menos de cinco.
- **Avanzar** puede ser un tramo corto (600 ms de partida) o andar seguido. En juegos sin marcar como de un jugador, solo
  andar seguido.
- **Parar de andar:** cualquiera de las cinco teclas lo detiene. Avanzar solo para; las demás paran y hacen su acción.
- **Girar sin pararse:** opción para que, andando seguido, los giros no detengan. Apagada de partida. **(P)**
- **Teclas vecinas:** opción para que las teclas sin usar no hagan nada. Nunca anula la parada de emergencia, la pausa ni las
  teclas de Windows.

**Pulsaciones tolerantes** (de partida en esta plantilla; se pueden ajustar) **(P)**
- La misma tecla otra vez en menos de 300 ms se ignora.
- Un roce de menos de 80 ms se ignora. Tiene un coste: la acción sale 80 ms más tarde.
- Una tecla que se queda apretada cuenta una sola vez.

### 4.2 General

Con «una tecla cada vez» de partida. Moverse es mantener; correr, agacharse, apuntar y bloquear se alternan.

| Izquierda | Derecha | Primera capa | Segunda capa |
|---|---|---|---|
| `W` `A` `S` `D` | `I` `J` `K` `L` | Moverse | Girar la cámara |
| `Q` | `U` | Atacar | Apuntar (sí/no) |
| `E` | `O` | Interactuar | Inventario |
| `R` | `Y` | Saltar | Recargar |
| `F` | `H` | Correr (sí/no) | Agacharse (sí/no) |
| `G` | `N` | Seguir andando (sí/no) | Lista de acciones |
| `Espacio` | `Espacio` | Tecla de capa | Volver |

La tecla de capa se pulsa y se suelta; tras una acción se vuelve a la primera capa. La cámara es la excepción: deja puesta la
segunda capa hasta pulsar otra vez la tecla de capa.

**Girar andando (23-12-2026, tras la segunda prueba de Miguel):** andar y girar usaban las mismas teclas. En «solo teclado»,
mientras el personaje va hacia delante, izquierda y derecha giran la cámara; parado, mueven de lado. Se pierde ir en diagonal
hacia delante; se puede quitar en los ajustes. El giro mantenido empieza suave y coge velocidad en medio segundo.

### 4.3 MMORPG

Aprobado por Miguel el 23-12-2026: **grupos de habilidades**. La primera pulsación abre un grupo y la segunda usa una de sus
cuatro habilidades. Son dieciséis con cuatro teclas, y nunca más de una habilidad por pulsación.

| Izquierda | Derecha | Qué hace |
|---|---|---|
| `W` `A` `S` `D` | `I` `J` `K` `L` | Moverse; izquierda y derecha giran al ir hacia delante |
| `Q` `E` `R` `F` | `U` `O` `Y` `H` | Abrir «Atacar», «Curar», «Defensa» u «Otros»; con uno abierto, usar su habilidad 1 a 4 |
| `Espacio` | `Espacio` | Siguiente objetivo |
| `T` | `P` | Interactuar |
| `C` | `M` | Seguir andando (sí/no) |
| `G` | `N` | Lista de acciones; con un grupo abierto, cerrarlo |

- Andar y girar no cierran el grupo. No hay límite de tiempo. Un hueco vacío no hace nada.
- Opción para dejar el grupo abierto tras usar una habilidad. Apagada de partida.
- Teclas del juego de partida: `1` a `0` y `Ctrl+1` a `Ctrl+6`. Se graban y se les cambia el nombre en «Teclas del juego».
- La cámara gira con el botón derecho mantenido, y `Intro` pausa para escribir en el chat.
- Solo teclado en esta versión.
- **Guía:** sin Hiladia no hay grupos; las cuatro teclas quedan para el primer grupo y el resto sale como «sin sitio cómodo».
  En FFXIV se recomienda la guía y su propia opción «Action Change Settings», que junta combos en un botón.

**Combinaciones propias:** nombre («Curar»), combinación grabada (`Ctrl+3`) y sitio, que puede ser una tecla o la lista. Una
combinación es una tecla con sus modificadores, pulsados a la vez; no admite varias teclas seguidas. Las acciones sin tecla
conocida (montura) salen como «Sin tecla: grábala» y no envían nada hasta entonces.

### 4.4 Formas de jugar (general y MMORPG)

- **Solo teclado:** las tablas de arriba.
- **Alternar:** la cámara y los clics se hacen con el ratón, y sus huecos de la segunda capa quedan libres para otras acciones.
  Lo que está alternado sigue activo mientras la mano cambia de sitio.
- **Solo ratón:** **(P, cambiado tras la prueba de la sección 8)**
    - izquierdo: el de siempre en el juego;
    - derecho: avanzar (sí/no);
    - central, al soltarlo: abre la lista; con ella abierta, usa la acción elegida;
    - rueda: elige en la lista, que incluye «Cerrar»;
    - laterales, si hay: interactuar y saltar.
    - Hiladia no puede evitar que estos botones lleguen también a algunos juegos. Por eso el asistente pide quitarles antes su
      función en los ajustes del juego. Si el juego no lo permite, avisa de que harán las dos cosas.

### 4.5 Lista de acciones

Letra grande, una acción por línea, sin límite de tiempo. Al usar una se cierra (se puede dejar abierta). El juego no se para
mientras se elige, y el asistente lo avisa.

### 4.6 Girar la cámara

Cada perfil usa uno de estos métodos, porque cambia según el juego: **(P)**
- mover el ratón;
- mover el ratón con el botón derecho mantenido (habitual en MMORPG);
- las teclas de girar del propio juego. En juegos en línea, este método gira mientras se mantiene la tecla, sin pasos.

El tamaño del paso se ajusta con un botón de prueba, porque depende de la sensibilidad de cada juego.

## 5. Activar, pausar y parar

- **Activar:** botón por juego en Hiladia. Nunca al abrir la app. Sin foco se queda en espera y vuelve al recuperar el foco.
- **Pausar:** `F1` (mano izquierda) o `F12` (derecha); en movilidad reducida, `F1`. Se puede cambiar.
- **Chat:** `Intro` pausa y deja escribir; `Intro` o `Esc` reanudan. De partida solo en la plantilla MMORPG. **(P)**
- **Parada de emergencia:** mantener `Esc` 2 s, o la tecla elegida. En «Solo ratón», también el botón central 2 s. Desactiva la
  capa y hay que volver a activarla desde Hiladia. La pulsación corta de `Esc` llega siempre al juego. Esa tecla no se puede
  asignar a otra cosa.
- **Se suelta todo** al parar, pausar o perder el foco, y si se bloquea el PC, aparece un antitrampas, se cierra Hiladia o falla
  una de sus partes.

## 6. En pantalla

Panel pequeño, que deja pasar los clics y se puede mover u ocultar. El estado va con texto, no solo con color.

```text
┌ Hiladia · ACTIVA ───────────────┐
│ [A] Girar izq.   [G] Girar der. │
│ [D] Avanzar      ▶ ANDANDO      │
│ [K] Interactuar  [Ñ] Lista      │
│ Parar todo: mantén Esc 2 s      │
└─────────────────────────────────┘
```

Estados: Activa, En pausa, Esperando al juego, Detenida. Muestra también la segunda capa y lo que está alternado. Si se oculta,
queda una marca mínima mientras la capa esté activa.

En la ventana principal, una sección «Capa 3 · Juego a una mano»: juego, plantilla, vía, «de un jugador», activar, y botones para
el asistente, editar teclas y ver la guía. Funciona sin iniciar la traducción.

## 7. Cómo se construye

### Opciones valoradas

| Opción | A favor | En contra |
|---|---|---|
| Tabla de tecla a tecla | Rápida de hacer | No admite pasos ni lista, y la capa 4 obligaría a rehacerla |
| **Acciones en medio (elegida)** | Teclado, ratón y mirada piden las mismas acciones; se prueba sin Windows | Algo más de trabajo inicial |
| Controlador (Interception) | Llega a más juegos | Lo bloquean varios antitrampas y hay que instalarlo |

### Piezas

| Archivo | Qué hace |
|---|---|
| `a11y/onehand/actions.py` | Catálogo de acciones y combinaciones propias |
| `a11y/onehand/profile.py` | Perfil por juego, guardado y validación |
| `a11y/onehand/templates.py` | Las plantillas de la sección 4 |
| `a11y/onehand/engine.py` | Motor: recibe eventos con su hora y devuelve si se bloquean y qué se envía. Sin Windows ni Qt |
| `a11y/onehand/guide.py` | Convierte un perfil en instrucciones |
| `a11y/onehand/anticheat.py` | Reconoce antitrampas a partir de listas de nombres |
| `a11y/platform/input_remap.py` | Ganchos, envío de teclas y proceso aparte |
| `a11y/ui/onehand_section.py`, `onehand_wizard.py`, `onehand_panel.py` | Sección, asistente y panel |

Cambios pequeños en `a11y/layers/__init__.py`, `a11y/ui/main_window.py`, `a11y/config.py` y `README.md`. No se tocan
`a11y/layers/translation.py` ni `a11y/ocr/`. `APP_ID` no cambia.

- **Datos:** ajustes comunes en `OneHandConfig`; perfiles en `<datos>/onehand/<juego>.json`, con número de versión. Un perfil
  dañado se aparta con una copia y no impide abrir la app.
- **Proceso aparte:** el gancho va en su propio proceso, para que leer la pantalla no retrase las teclas. El gancho de ratón solo
  se instala si hace falta, y nunca se cuenta con que bloquee.
    - Si deja de recibir señal de Hiladia durante 5 s, suelta todo y termina.
    - Si es él quien cae, Hiladia suelta las teclas que tenía pulsadas.
- **Envío:** por código físico de tecla. Los eventos propios se reconocen para no procesarlos dos veces. Los enviados por otros
  programas pasan sin cambios.
- **Gancho perdido:** Windows puede quitarlo sin avisar. Se comprueba aparte el estado de las teclas para detectarlo, soltar
  todo y avisar. La parada de emergencia no depende solo del gancho.
- **Regla de pares:** si se bloqueó el «pulsar» de una tecla, se bloquea también su «soltar», aunque entre medias se pause o
  cambie el foco. Todo lo enviado como «pulsar» acaba en «soltar».

## 8. Lo que se ha comprobado y lo que falta

Prueba desechable del 2026-12-23 en Content Warning (Unity 6, sin antitrampas a la vista), con pulsaciones simuladas:

| Qué | Resultado |
|---|---|
| Bloquear una tecla | Funciona: el personaje no se mueve, y la tecla no llega por Raw Input (0 de 10) |
| Enviar otra en su lugar | Funciona: `I` mueve igual que `W` |
| Girar la cámara moviendo el ratón | Funciona |
| Bloquear botón central y rueda | **No funciona** con Raw Input: llegan todos |
| Tiempo dentro del gancho | Mediana 0,01 ms, máximo 1 ms, sin carga en el PC |

Con el código de la primera versión, en el mismo juego: giro de ida y vuelta exacto, tramo corto que se para solo, roce de 30 ms
ignorado, lista y parada de emergencia andando. Un paso de 300 giraba unos 12°. El de partida es 200 (unos 8°) y
mantener la tecla sigue girando; eso falta probarlo dentro del juego.

Falta comprobar: teclado y ratón físicos, efecto en los FPS, retardo con la traducción en marcha y otros juegos.
Objetivo de retardo: menos de 5 ms en el 99 % de las pulsaciones.

## 9. Pruebas

**Automáticas:** motor (capas, alternar, pasos, lista, tolerancias, parada, pares, foco), perfiles, plantillas completas y sin
teclas repetidas, guía, antitrampas, y que las combinaciones no admitan secuencias. Se ejecuta la batería completa.

**A mano, en un juego de un jugador sin antitrampas:**
- recorrer una habitación con la plantilla de partida, y otra vez con teclas elegidas a mano;
- parar con `Esc`, cambiar de ventana andando y cerrar Hiladia andando: nada debe quedar pulsado;
- usar la lista, la segunda capa y una combinación propia;
- comparar los FPS con la capa activa e inactiva;
- probarlo con la persona a la que va dirigido, que decide si los tiempos de partida valen.

## 10. Orden

1. Prueba desechable de la sección 8 (hecha).
2. Motor, perfiles y plantilla de movilidad reducida, con tests.
3. Parte de Windows, parada de emergencia y antitrampas.
4. Sección, asistente, panel y guía.
5. Plantillas general y MMORPG, combinaciones propias y las tres formas de jugar.
6. README: «nunca toca el juego» pasa a explicar la excepción de la capa 3.

Sin commit ni push hasta que Miguel lo pida.
