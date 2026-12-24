# Capa 3: la IA prepara los controles de cada juego

Fecha: 2026-12-24 · Estado: **aprobado** · Punto de partida: 0.27.0

Amplía el [diseño de la capa 3](2026-12-23-capa3-juego-a-una-mano-design.md), que sigue valiendo salvo donde aquí se diga otra
cosa. Las decisiones marcadas con **(P)** son propuestas mías que Miguel no ha visto antes de este documento.

## 1. Para qué

Adaptar todos los juegos posibles sin hacer una plantilla a mano para cada uno.

**Qué falló hasta ahora**
- Hiladia enviaba teclas habituales (`W A S D`, `E`) a juegos que usan otras, y parecía que no hacía nada.
- Las teclas de partida se ajustaron con alguien que puede mantenerlas. Para quien se cansa, mantener y soltar a tiempo es
  justo lo difícil.

**Objetivos**
- Describir a la persona una sola vez y usarlo en todos los juegos.
- Sacar las teclas de un juego de su propia pantalla de controles.
- Poder jugar sin mantener teclas ni pulsar dos a la vez.
- Comprobar que funciona antes de darlo por hecho.
- Tener un camino claro para pedir permiso en los juegos con antitrampas.

**No entra**
- Que la IA juegue, elija por el jugador o reaccione a la partida.
- Saltarse antitrampas u ocultarse de ellos.
- Mandos y mirada (capa 4). Podrán usar las mismas acciones.
- Prometer «todos los juegos».

**Sería un fracaso si**
- obliga a hacer esfuerzo para configurarla;
- pone una tecla inventada por la IA sin que nadie la revise;
- algún dato de la persona sale de su PC.

## 2. Límites

Siguen los siete límites del diseño anterior. Se añaden:

1. **La IA solo trabaja al configurar.** Con la capa activa no se la consulta.
2. **La IA no decide sola.** Todo lo que propone se ve y se aprueba antes de usarse.
3. **El perfil de la persona no se envía a ninguna IA ni se comparte.**
4. Un juego con antitrampas solo se desbloquea con permiso escrito del estudio y en una versión publicada de Hiladia.

## 3. Cómo encaja

```text
Persona (una vez) ─────────────┐
                               ├─► Reparto ─► Revisar ─► Probar ─► Jugar
Juego: captura ─► texto ─► IA ─┘   (reglas)
```

### Opciones valoradas

| Opción | A favor | En contra |
|---|---|---|
| Una plantilla a mano por juego | Fiable | No acaba nunca |
| La IA hace todo, también el reparto | Poco código | Habría que enviarle datos de la persona, cambia de un día a otro y no se puede probar |
| **La IA lee el juego y unas reglas reparten (elegida) (P)** | Se puede probar, es privado y funciona sin IA | Hay que escribir las reglas |

Esto cambia un detalle de lo hablado: la IA dice **qué acciones hay, con qué tecla y cuáles importan más**. En qué tecla cómoda
va cada una lo deciden reglas fijas.

## 4. La persona

Un asistente de un minuto. Nada de puntuaciones ni pruebas de velocidad.

1. «Apoya la mano donde descanse y pulsa las teclas que te salgan cómodas, de la mejor a la peor.» De una a ocho. Se puede
   terminar en cualquier momento.
2. «¿Puedes mantener una tecla pulsada?» — No · Un poco · Sí
3. «¿Usas el ratón?» — No · Solo un poco · Sí
4. Dos o tres toques en una de esas teclas, para ajustar los tiempos. Se puede saltar. **(P)**

- Las preguntas son sobre lo que resulta cómodo. No se pregunta por diagnósticos ni se guarda nada parecido.
- Otra persona puede rellenarlo, salvo las teclas.
- Se guarda en `<datos>/onehand_persona.json`, fuera de los perfiles porque hay juegos llamados «Persona». Se puede repetir y borrar.
- De los toques solo se guardan los tiempos calculados, no las pulsaciones.

## 5. Modo «Sin esfuerzo»

Es la plantilla de partida cuando alguien responde «No» o «Un poco» a mantener.

| Tecla cómoda | Cámara libre | Cámara fija (como FF7 original) |
|---|---|---|
| 1.ª | Andar / parar | Aceptar o usar |
| 2.ª | Girar a la izquierda | Arriba |
| 3.ª | Girar a la derecha | Abajo |
| 4.ª | Usar | Izquierda |
| 5.ª | Lista de acciones | Derecha |
| 6.ª | — | Lista de acciones |

> **Cambio tras la primera prueba de Miguel en FF7 (24-12-2026).** Repartir solo por comodidad ponía «avanzar» en la `A` y girar
> en `W` y `S`. Ahora, si las teclas elegidas tienen forma de flechas, las direcciones van en ellas y el resto se reparte por
> comodidad. Con cinco teclas y cámara fija son las cuatro direcciones y la lista, con «usar» la primera. Quien puede mantener
> anda manteniendo y no tiene modo menú. La primera vez se pregunta quién mueve la cámara y qué teclas usa el juego, y se
> pueden quitar las acciones que el juego no tiene. FF7 (Steam Edition) viene preparado con las teclas de su propia pantalla:
> no usa el teclado numérico. Comprobado en el juego: andar, parar, menú y cursor. También un combate entero con seis teclas: atacar son dos toques de «usar»; elegir otra cosa
> pide el modo menú (dos toques para ponerlo y dos para quitarlo), porque sin él el cursor corre solo. Falta probarlo con una persona.

- **Andar:** un toque anda y otro para. Girar no detiene.
- **Girar:** cada toque gira lo mismo y se detiene solo, aunque se tarde en soltar.
- **Mirar arriba y abajo:** sin tecla de partida, para que la cámara no se vaya al suelo. Está en la lista.
- **Toques sin querer:** se ignoran los roces y las repeticiones, con los tiempos del asistente.
- **Ir hacia atrás**, si tiene tecla o se elige en la lista, funciona igual: un toque anda y otro para.
- **Cuánto gira cada toque** se ajusta con la barra de la capa, también jugando.
- **Si puede mantener** («Sí»), un toque hace lo mismo y mantener sigue hasta soltar.
- **Si usa el ratón** («Sí»), girar deja su tecla a otras acciones.
- **Menús con cámara libre:** el modo menú también existe; andar y girar hacen de flechas.
- **Menos teclas que acciones:** lo que no cabe va a la lista. Con tres o más, la última tecla es siempre la lista. **(P)**
- **Una o dos teclas:** la lista avanza sola y un toque usa la acción marcada. Solo se mueve la lista: no se envía nada al juego
  hasta el toque. **(P)**

### Cámara fija y menús

En juegos sin cámara que girar se anda en cuatro direcciones. Un toque en una dirección anda hacia allí, otra la cambia y la
misma tecla, o aceptar, para.

En un menú eso no sirve: hace falta que cada toque mueva el cursor una sola vez. Hiladia no sabe si hay un menú abierto, así que:

- habrá un **modo menú** que se pone y se quita desde la lista o con una tecla propia, si sobra;
- en modo menú, cada toque de dirección es una pulsación corta;
- el panel dice en grande en qué modo está.

**Es la parte más dudosa.** FF7 entra en combate sin avisar y su combate es un menú: habría que cambiar de modo en cada combate.
Antes de construir el resto se prueba en el juego. Si cansa más de lo que ayuda, la alternativa es que en cámara fija una
dirección ande un tramo corto, que vale también para mover el cursor. Eso solo se puede en juegos marcados como de un jugador,
por el límite 2 del diseño anterior. **(P)**

## 6. El juego

### Conseguir la pantalla de controles

- Botón «Capturar los controles», con el juego en su pantalla de controles. Se pueden hacer varias capturas si hay que bajar.
- También vale una imagen guardada o pegada. Hace falta para los juegos que Windows no deja capturar, como los que se ejecutan
  como administrador.

### Leerla

1. El lector de texto que ya tiene Hiladia saca las palabras y su sitio. La imagen no sale del PC.
2. La IA recibe **solo ese texto** y el nombre del juego. Devuelve una lista: acción, tecla, a qué equivale (andar, usar, saltar,
   menú…) y lo importante que es.
3. Hiladia comprueba cada fila:
    - la tecla existe y es una combinación permitida;
    - aparece en el texto leído, en la misma fila;
    - no contradice a otra.
4. Lo que no pasa se marca **«Sin confirmar»** y se pide pulsar esa tecla. Nunca se rellena por suposición.

Una letra suelta se lee mal a menudo, y muchos juegos dibujan las teclas (ratón, espacio). Por eso confirmar pulsando tiene que
ser rápido: es el camino normal, no un error.

### Qué IA

- La que ya esté elegida en los ajustes de traducción. Se recomienda Ollama, que funciona en el PC y es gratis.
- Con una IA de internet, se enseña el texto antes de enviarlo la primera vez. **(P)**
- **Sin IA también funciona:** se reconocen las palabras más comunes («adelante», «saltar», «interact») y el resto se pregunta.
- Se reutiliza la conexión de `a11y/translate/llm.py` y `claude.py`, sin cambiarlos.

### Guardarlo

`<datos>/onehand/controles/<juego>.json`: nombre, programa, tipo de cámara, acciones con su tecla y si están confirmadas. Va
aparte del perfil. Las teclas de FF7 Rebirth, que hoy están en `games.py`, pasan a ser uno más.

## 7. Revisar y probar

**Revisar.** Una tabla de tres columnas: «Tú pulsas», «Hace» y «El juego recibe». Se cambia cualquier fila pulsando.

**Probar.** Tras activar, el panel pide un toque de andar y pregunta «¿Se ha movido?».

- **Sí:** queda guardado como probado.
- **No:** se mira por orden si el juego está delante, si llegan las pulsaciones, si se envían y si las teclas son las del juego.
  Se dice en una frase qué falla y qué hacer.

La pregunta la contesta quien juega o quien le ayude. Hiladia no intenta adivinarlo mirando la pantalla.

## 8. Juegos con antitrampas

Siguen bloqueados para reasignar, sin botón para saltárselo. La guía sí se ofrece, con los controles leídos y las teclas cómodas
de la persona: dice qué cambiar en los ajustes del juego.

**Pedir permiso**, cuando Hiladia esté publicada oficialmente:

1. Se escribe al estudio qué hace la herramienta, con enlace al código y sin datos de nadie.
2. Se pregunta si lo permiten, en qué condiciones y si su antitrampas la reconocerá. Un «sí» no evita un bloqueo automático.
3. Se apunta: juego, fecha, respuesta y condiciones. Las respuestas se guardan fuera del repositorio, porque es público. **(P)**
4. Con un «sí» por escrito, el juego entra en una lista dentro de Hiladia en la siguiente versión.

La lista dice juego, antitrampas y fecha. Solo levanta el bloqueo de esa pareja: si hay en marcha otro antitrampas, sigue
bloqueado. No se puede ampliar desde los ajustes. Si un estudio cambia de idea, se quita en una actualización.

Sin respuesta es que no.

## 9. Compartir controles (más adelante)

Los controles de un juego se podrían compartir con el servidor de comunidad que ya existe, solo si se acepta. Nunca el perfil de
la persona, ni qué teclas cómodas usa. Lo recibido se valida y se revisa igual que lo que lee la IA.

## 10. Piezas

| Archivo | Qué hace |
|---|---|
| `a11y/onehand/person.py` | Perfil de la persona, guardado y validación |
| `a11y/onehand/controls.py` | Controles de un juego, guardado y validación; nombres de teclas en varios idiomas |
| `a11y/onehand/reader.py` | Del texto leído a la lista de acciones, con IA o sin ella, y sus comprobaciones |
| `a11y/onehand/layout.py` | Reglas: persona + controles → perfil |
| `a11y/onehand/permissions.py` | Juegos con permiso escrito. Empieza vacío |
| `a11y/onehand/engine.py` | Se añade andar en cuatro direcciones y el modo menú |
| `a11y/onehand/keys.py` | Se añaden los nombres del teclado numérico |
| `a11y/ui/onehand_setup.py` | Asistente, captura, revisión y prueba |

Todo lo de `a11y/onehand/` sigue sin depender de Windows ni de Qt. Los perfiles ya guardados se siguen abriendo igual.

## 11. Pruebas

**Automáticas**
- Reparto con una a ocho teclas, para cámara libre y fija: ninguna acción se pierde y ninguna tecla se repite.
- Con «No» a mantener, ninguna acción del reparto exige mantener.
- Lectura con respuestas de IA simuladas: tecla inventada, repetida, en otra fila, respuesta rota o vacía. Nada sin confirmar
  llega a un perfil activo.
- Lo que se envía a la IA no incluye nada de la persona.
- Direcciones y modo menú: un toque, una acción, y todo lo pulsado se suelta.
- Permisos: solo levantan el bloqueo de su juego y su antitrampas.

**A mano**
- Pantallas de controles reales de cinco juegos, contando cuántas teclas se leen bien. Ese dato decide si la IA compensa.
- FF7 original de principio a fin: configurar, andar, menú y un combate.
- Con la persona a la que va dirigido, en ratos cortos y parando si molesta. **Su opinión decide**, no que los tests pasen.

## 12. Orden

1. **Prueba rápida en FF7 original** de las cuatro direcciones y el modo menú. Decide la sección 5.
2. **Persona, reparto y «Sin esfuerzo»**, poniendo las teclas del juego a mano. Ya sirve para jugar.
3. **Leer los controles** con captura e IA.
4. **Prueba guiada** y guía con los controles leídos.
5. **Permisos**, cuando se publique oficialmente.
6. **Compartir controles.**

Cada paso es una versión que se puede probar.

## 13. Falta saber

- Qué versión de FF7 original usa quien lo va a probar: la de 2013 tiene otras teclas.
- Si el modo menú automático falla con otro color de ventanas: el juego deja cambiarlo y solo se reconoce el azul de partida.

## Modo menú automático (24-12-2026, pedido por Miguel tras probar los combates)

- Un hilo mira la ventana del juego cada 0,15 s y busca cuadros de azul puro con forma de rectángulo (`onehand/menus.py`). Solo
  mira la imagen: no lee la memoria del juego ni pulsa nada. Solo cambia qué hará el siguiente toque.
- Hacen falta 2 lecturas para poner el modo y 4 para quitarlo. En negro no se cambia de modo, pero se deja de andar: si no, al
  cruzar una puerta se seguía andando y se volvía a entrar por ella.
- Solo avisa al cambiar, así que lo que se elija a mano se respeta. Se puede quitar en «Editar todo…».
- Solo se usa si se anda a toques y el juego está marcado con `blue_menus` en `games.py`. Por ahora, solo FF7 (Steam Edition).
- Comprobado en el juego: menú principal, diálogos, poner nombre, un combate que empieza andando, magia y victoria.
- Con cuántas teclas empieza a ser cómodo jugar. Los números de la sección 5 son de partida, sin probar.

## Correr y huir a toques (0.29.0, pedido por Miguel)

- Un toque pone «Correr» y otro lo quita. Su tecla solo se mantiene mientras se anda: en FF7 es también la de cancelar, y
  mantenida quieto o en un menú cerraría cosas. Se recuerda al parar, en los menús y al cambiar de pantalla.
- «Huir del combate» deja puestas las dos teclas que pide FF7 y las suelta cuando acaba el combate.
- Un perfil de FF7 ya hecho recibe las dos acciones en su lista, sin cambiar sus teclas (`added` y `rev` en `games.py`).
- Comprobado con el proceso real en una ventana de pruebas. Falta verlo dentro del juego.
