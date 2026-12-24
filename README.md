# Hiladia

Capas de accesibilidad para videojuegos, de menos a más intrusivas. La app nunca
inyecta código en el juego ni lee su memoria: mira la pantalla y dibuja encima.

[![Invítame a un Ko-fi](https://img.shields.io/badge/Ko--fi-Apoyar%20Hiladia-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/amrasmithandir95)

**[Descargar Hiladia para Windows](https://github.com/Amras95/Hiladia/releases/latest)** (el archivo `Hiladia-Setup-….exe`).
Es gratis. Si te ayuda, puedes apoyarla en [Ko-fi](https://ko-fi.com/amrasmithandir95).

**La excepción es la capa 3 (juego a una mano), solo si eliges *Reasignar*:** recibe tus pulsaciones y envía otras al
juego. Está apagada de partida, avisa antes de activarse y no funciona si detecta un antitrampas. Que no lo detecte no
asegura que esté permitido: en juegos en línea, mira antes sus normas.

| Capa | Qué hace | Estado |
|---|---|---|
| 1 · Traducción en pantalla | OCR del juego y traducción en un panel que deja pasar los clics | **Hecha** |
| 2 · Avisos de ataques | Patrones de enemigos guardados en local y aviso de la zona que hay que esquivar | Pendiente |
| 3 · Juego a una mano | Lleva los controles a las teclas que mejor te vengan, con guía o reasignando | **Primera versión** (los grupos de MMORPG, sin probar aún en un juego) |
| 4 · Control con la mirada | Botones grandes en pantalla que se eligen mirándolos | En pruebas |

> El nombre visible está en `APP_NAME` (`a11y/__init__.py`). `APP_ID` es el nombre de la carpeta de datos: no lo cambies
> después de publicar la app, o se perderán la configuración, la caché y los glosarios. Por eso sigue siendo
> `AriadnaGuide`: hasta la 0.20.0 la app se llamaba Ariadna Guide. También se conservan los formatos `ariadna-…/1` de las
> fan-traducciones, para que los paquetes ya hechos sigan valiendo.

## Instalación desde el código (Windows 10 2004+ / 11)

1. Instala Python 3.11 o 3.12 desde python.org (marca *Add to PATH*).
2. Haz doble clic en **`install.bat`**. Crea `.venv` e instala todo (la primera vez tarda unos minutos).
3. Haz doble clic en **`run.bat`**. Si algo falla, usa `run.bat debug` para ver la consola.

### Ejecutable (.exe)

Ejecuta **`build_exe.bat`**. Instala lo necesario si hace falta y genera `dist\Hiladia\Hiladia.exe`, más un acceso
directo *Hiladia* en la carpeta del proyecto. Para usar el `.exe` no hace falta Python. Si quieres llevarlo a otro
PC, copia la carpeta `dist\Hiladia` entera.

Equivalente manual:
```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-optional.txt
python -m a11y
```

### Publicar una versión

`publicar.bat` genera el instalador, sube el código a `main` y crea la versión en GitHub (*Releases*). Quien tenga Hiladia
instalada verá el aviso al abrirla y se actualizará con un clic. Pide confirmación antes de publicar. La primera vez instala
GitHub CLI y abre el navegador para iniciar sesión. Todos los cambios tienen que estar en un commit.

La app mira en GitHub al abrirse (se quita en *Ajustes → Esta aplicación*). Solo instala lo que se publica en este repositorio y
si su huella SHA-256 coincide.

### Instalador para probarla en otros PC

`build_installer.bat` crea `dist\Hiladia-Setup-<versión>.exe`: un instalador normal (asistente en español,
accesos directos en el menú Inicio y en el escritorio, desinstalable desde *Configuración → Aplicaciones*). No
necesita Python ni permisos de administrador; se instala en `%LOCALAPPDATA%\Programs\Hiladia`. La primera vez
instala NSIS (el programa que fabrica el instalador) con winget.

Como el instalador no está firmado, Windows SmartScreen puede avisar: *Más información → Ejecutar de todas formas*.

## Uso

1. **Elegir pantalla o ventana…**: abre un selector con miniaturas, como el de *Compartir pantalla* de Discord.
2. **Zona con texto**: puedes usar una zona predefinida (por ejemplo, *Tercio inferior* para los diálogos) o dibujarla.
   Si lee menos superficie, gasta menos CPU y comete menos errores.
3. Elige **idioma del juego** e **idioma de destino**.
4. **Cómo mostrarlo**:
   - *Panel tipo subtítulos*: no tapa nada del juego. Se mueve y se redimensiona con **Mover / redimensionar panel** o con `Ctrl+Alt+E`.
   - *Encima del texto original*: sustituye visualmente cada texto por su traducción.
5. **▶ Iniciar traducción**.

### Atajos globales (también funcionan con el juego en primer plano)

| Atajo | Acción |
|---|---|
| `Ctrl+Alt+P` | Iniciar / pausar la traducción |
| `Ctrl+Alt+T` | Mostrar / ocultar las traducciones |
| `Ctrl+Alt+E` | Mover / redimensionar el panel |
| `Ctrl+Alt+R` | Dibujar la zona con texto |
| `Ctrl+Alt+O` | Mostrar / ocultar el texto original |
| `Ctrl+Alt+D` | Grabar / parar la depuración |
| `Ctrl+Alt+M` | Marcar «aquí ha pasado algo raro» (grabando la depuración) |

Se pueden cambiar en *Aplicación → Ajustes → Atajos*.

### Juego a una mano (capa 3)

1. Abre el juego, elígelo en la lista por su título (o pulsa **Elegir aplicación abierta…** y búscalo con miniaturas). Cada juego guarda su perfil.
2. Elige una plantilla:
   - **Sin esfuerzo:** todo a toques, sin mantener ninguna tecla. La primera vez pregunta qué teclas te resultan cómodas, de
     una a ocho, y vale para todos los juegos. Un toque anda y otro para; cada giro se detiene solo, y lo que no cabe en tus
     teclas va a una lista. Con una o dos teclas, la lista avanza sola y un toque elige. En **Teclas del juego…** se ponen
     las del juego pulsándolas una a una. El **modo menú** hace que cada toque mueva el cursor una sola vez; en Final Fantasy VII (Steam Edition) se pone y se quita solo,
     porque Hiladia reconoce en la imagen los combates, menús y diálogos, y además se deja de andar al cambiar de pantalla. **Correr**
     se pone y se quita con un toque, y solo mantiene su tecla mientras se anda. Si eliges teclas con
     forma de flechas (`W` `A` `S` `D`, `I` `J` `K` `L`…), andar va en ellas. Si puedes mantener teclas, se anda como siempre.
   - **Movilidad reducida:** pocas teclas juntas. `W` y `S` andan, `A` y `D` giran la cámara, `R` y `F` miran arriba y abajo,
     `E` usa y `Q` abre una lista con todo lo demás. Con la mano derecha: `I` `K`, `J` `L`, `Y` `H`, `O` y `U`. Un toque hace un paso; mantener la tecla sigue hasta soltarla. Con
     **Elegir teclas pulsándolas…** valen las que mejor te salgan, con cualquier mano, y bastan cinco o menos.
   - **General:** para la mano izquierda o la derecha, solo con teclado, alternando con el ratón o solo con el ratón.
     Solo con teclado, `A` y `D` te mueven de lado si estás quieto y giran la cámara mientras vas hacia delante. Con
     `Espacio`, WASD pasa a mover la cámara.
   - **MMORPG:** dieciséis habilidades con cuatro teclas. `Q`, `E`, `R` y `F` abren los grupos «Atacar», «Curar», «Defensa» y
     «Otros»; con uno abierto, esas mismas teclas usan sus habilidades, una por pulsación. `G` lo cierra. Los grupos se
     cambian en **Editar todo… → Grupos**. En juegos que prohíben herramientas externas, como Final Fantasy XIV, usa la guía.
3. Elige cómo llega al juego:
   - **Guía:** te dice qué tecla poner a cada acción en los ajustes del juego. Hiladia no toca nada.
   - **Reasignar:** Hiladia cambia las teclas mientras juegas. Solo así hay pasos, lista de acciones, segunda capa y teclas
     que se quedan puestas con una pulsación.
4. En **Editar todo… → Teclas del juego**, comprueba que las teclas coinciden con los controles del juego. Ahí también se
   graban combinaciones propias, como `Ctrl+3`.

| Tecla | Qué hace |
|---|---|
| Mantener `Esc` 2 segundos | **Parada de emergencia:** suelta todo y desactiva la capa |
| `F1` (`F12` con la mano derecha) | Pausar y seguir |

- **Una pulsación, una acción.** No hay secuencias ni repeticiones automáticas.
- **Tramos cortos:** avanzar un poco y pararse solo está disponible si marcas que juegas sin otras personas.
- **Teclas de cada juego:** Hiladia envía las más habituales. En Final Fantasy VII (Steam Edition) y VII Rebirth pone ya las suyas; en los demás,
  si una acción no hace nada, graba la correcta en **Editar todo… → Teclas del juego**.
- **Solo teclado y ratón:** no cambia los botones de un mando.
- **Si parece que no hace nada:** el estado dice cuántas pulsaciones ha recibido y enviado, y si está esperando a otro programa.
- **Velocidad de giro:** se cambia con la barra de la capa, también mientras juegas.
- **Tus teclas cómodas** se guardan solo en tu PC y se borran en **Sobre ti… → Borrar mis datos**.
- **Pulsaciones tolerantes:** se pueden ignorar los roces y los toques repetidos (*Movimiento y tolerancia*).
- **Se para sola** al salir del juego, y suelta todo si Hiladia falla o se cierra.
- **No funciona** con juegos abiertos como administrador. Algunos juegos ven los botones del ratón aunque Hiladia los use:
  en «Solo ratón», quítales antes su función en los ajustes del juego.

### Control con la mirada (en pruebas)

Ocho botones grandes en los bordes de la pantalla y el centro libre. Se mira uno hasta que se llena y se elige, sin pulsar
nada. Los giros duran mientras se miran; lo demás se hace una vez y, para repetir, hay que apartar la mirada. «Más» cambia de
página y «Descansar» suelta todo y esconde los demás botones. Empieza siempre descansando.

Usa el juego y las teclas elegidos en la capa 3, con su mismo bloqueo por antitrampas y su parada de emergencia. No se pueden
activar las dos a la vez. «Probar sin juego» enseña el tablero sin enviar nada.

Se apunta de dos maneras:

- **Con el puntero**, sin clic, o con un aparato que lo mueva con los ojos o la cabeza. No sirve en juegos que lo ocultan o
  giran la cámara con él.
- **Con los ojos, por la cámara.** Primero hay que calibrarla: mirar nueve puntos, sin pulsar nada. Una webcam acierta por
  zonas, así que se elige el botón más cercano a la mirada. Ayuda tener luz delante, estar cerca y no mover mucho la cabeza;
  si cambias de postura, repite la calibración. Si deja de ver la cara 3 segundos, suelta todo y descansa.

La cámara está apagada hasta que se calibra, se prueba o se activa, y la primera vez se pide permiso. Las imágenes no se guardan
ni salen del PC. Los modelos que encuentran la cara y los iris son de MediaPipe (ver `a11y/gaze/models/LEEME.md`).

### Traductores

| Traductor | Límite | Notas |
|---|---|---|
| **Local, sin conexión** (por defecto) | Ninguno | Descarga una sola vez el modelo de cada par de idiomas (~100 MB). Si no hay modelo directo, pasa por el inglés (ja→en→es). Su calidad es algo menor que la de Google o DeepL. |
| **IA a elegir** | Ollama o LM Studio: **gratis y sin límites** (en tu PC). Servicios con tu clave: según su plan | Entiende modismos como Claude. Con Ollama, la app descarga sola el modelo (`gemma3:4b`, ~3 GB). También vale para OpenRouter (tiene modelos gratuitos), Groq, Mistral, OpenAI o cualquier servicio compatible con OpenAI. |
| **IA Claude** | Depende de tu cuenta de la API | Necesita clave. Es la de mejor calidad: entiende modismos ("did a real number on us"), el tono de cada personaje y el contexto de las frases anteriores. Usa `claude-haiku-4-5-20251001` por defecto, que es rápido y barato. |
| Google (gratis) | Bloquea si recibe muchas peticiones | La app se limita a 20 peticiones por minuto y, si Google la bloquea, cambia sola al traductor local durante unos minutos. |
| DeepL | 500 000 caracteres al mes gratis | Necesita clave. Es el de mejor calidad para idiomas europeos. La app le pasa las frases anteriores del diálogo como contexto y le pide traducir las expresiones por su sentido. |
| Microsoft Translator | 2 millones de caracteres al mes gratis | Necesita clave y región de Azure (plan F0). |

Para gastar menos peticiones:
- La caché guarda todo lo que ya se ha traducido.
- Si el OCR lee casi lo mismo («Contlnue»), reutiliza la traducción. Si cambia un número, no.
- Los textos que el traductor devuelve vacíos no se vuelven a pedir durante 30 s.
- La línea de estado muestra cuántas peticiones lleva la sesión.

### Dos velocidades

Si eliges un traductor que no es el local (IA, DeepL…), la app muestra **al instante** la traducción local y, en
cuanto llega la buena, la **sustituye en pantalla** y la guarda en la caché. La próxima vez que salga ese texto
aparecerá directamente la buena. Se puede desactivar en *Ajustes → Traducción*.

### Conocer el juego por internet

Al elegir la ventana de un juego (o al iniciar la traducción), la app busca el juego por el título de la ventana y
descarga los nombres que no deben traducirse. Lo hace una vez cada 30 días por juego.
- **Wikidata:** personajes del juego y de su saga, con su **nombre oficial en tu idioma** cuando existe
  (成歩堂龍一 → «Phoenix Wright»).
- **El wiki del juego en Fandom:** personajes, lugares, organizaciones y terminología.
- **No guarda lugares con palabras corrientes** («Prosecutors Building»), porque esos sí se traducen.
- **Añade los apellidos raros sueltos** («Edgeworth», pero no «Miles»).
- **Solo descarga nombres:** no se bajan guiones ni textos del juego.

Los términos aparecen en el glosario como «De internet» y nunca pisan lo que hayas añadido o corregido tú.

### Glosario del juego (nombres y conceptos que no se traducen)

Cada juego tiene su glosario. Cuando eliges una ventana, el glosario toma el nombre del ejecutable; si capturas la
pantalla completa, puedes escribir el nombre del juego en *Glosario del juego*.

- **No aprende de títulos ni de nombres de objetos.** En textos como «Used Blowtorch» o «Winter Wing Photo», la mayúscula
  de cada palabra no indica nombre propio, así que no cuentan.
- **Aprende sola.** Si una palabra o un nombre sale con mayúscula en mitad de varias frases distintas (3 por defecto),
  lo trata como un término propio del juego («Kaname Date», «Somnium», «Kingdom of Hyrule») y deja de traducirlo.
  Cuando aprende algo nuevo, lo avisa en la barra de estado.
- **Evita falsos positivos.**
  - No cuenta la mayúscula del principio de frase.
  - Ignora el vocabulario típico de interfaz («Press Start», «Options»…).
  - Descarta un término si también aparece en minúscula («date»).
  - No protege palabras comunes («Potion», «Iron Sword»): esas sí deben traducirse.
  - Una palabra común solo se protege si forma parte de un nombre ya aprendido: «Date» a secas, tras aprender
    «Kaname Date».
- **Solo aprende de texto estable.** Un diálogo a medio escribir no cuenta, y una misma frase nunca cuenta dos veces.
- **Lo puedes corregir.** *Ver glosario…* (`Ctrl+G`) permite:
  - añadir términos;
  - marcar uno como «No es un término»;
  - fijar una traducción concreta («Psync» → «Psincronización»);
  - exportar e importar el glosario en JSON para compartirlo con otros jugadores.
- **Cómo se protege.**
  - Con DeepL se usan etiquetas `<keep>` nativas.
  - Con Google, el término se cambia por un nombre inventado («Zorbak»), que el traductor deja igual, y después se
    restaura. Si el traductor lo estropea, el texto se vuelve a traducir sin proteger, para no perderlo.
- **La caché tiene en cuenta el glosario.** Cuando aprende un término, las frases que lo contienen se retraducen solas.

### Libro de traducciones del juego

Cada frase que se traduce con el traductor elegido (DeepL, una IA…) se apunta en el libro del juego, con la imagen
de cómo salía en pantalla. Cuando vuelve a salir (aunque el OCR la lea con alguna letra distinta), se pone esa
traducción al momento, sin volver a traducirla. Los trozos de frase («Ayer fui») se borran solos cuando está la
frase entera («Ayer fui a mi casa»). La traducción rápida provisional nunca entra en el libro.

- *Aplicación → Libro de traducciones del juego* (`Ctrl+L`): cada frase con su imagen, el original y la traducción.
  Haz doble clic en una traducción para corregirla: **tus correcciones mandan siempre** (salen en verde), por
  encima del traductor y de las fan-traducciones.
- El libro es un archivo de texto en `%APPDATA%\AriadnaGuide\referencia\<juego>\traducciones_en-es.txt`
  (original, traducción, estado y nombre de la imagen, separados por tabuladores) con las imágenes en `imagenes\`.
  Puedes editarlo con cualquier editor; la app lo vuelve a leer sola.

### Fan-traducciones

Son traducciones hechas por la comunidad. Si la app reconoce una de sus líneas, la muestra antes que cualquier
traductor, aunque el OCR lea alguna letra mal. Su glosario se aplica también, pero lo que añades o corriges tú
manda sobre él.

- **Buscar:** en *Fan-traducciones → Buscar* consulta los repositorios configurados y encuentra las de este juego
  (por ejecutable, Wikidata o título), filtrando por tu idioma. Marcas las que quieras y se instalan.
- **Instaladas:** puedes activarlas, desactivarlas, exportarlas, importar un `.json` que te pasen o eliminarlas.
- **Crear / editar** (para traductores): juegas con la traducción activada y cada texto que aparece se guarda con un
  borrador automático. Lo corriges y pulsas *Guardar y activar* o *Exportar .json…*. Los borradores sin revisar no
  se exportan salvo que lo marques.
- **Repositorio propio:** `docs/fan-translations-repo/` es una plantilla lista para subir a GitHub, y
  `tools/build_fan_index.py` genera su `index.json` validando cada paquete.
- **Formato:** está documentado en `a11y/fan/pack.py`. Se puede exportar sin el texto original (solo una huella de
  cada línea) para no publicar frases del juego.

### Lee siempre el texto original

Cuando eliges la **ventana** del juego, la app lee su contenido directamente con *Windows Graphics Capture*
(*Ajustes → Captura de ventanas → Automático*). Así nunca ve sus propias traducciones y siempre detecta el texto
que aparece debajo. Si capturas la pantalla entera y Windows no permite ocultar el overlay, la app lo avisa.
La barra de estado indica cómo se está leyendo («Leyendo la ventana del juego» o «Leyendo la pantalla»).

### Texto nuevo al momento

- La app mira cada 0,5 s si ha cambiado algo, **zona a zona** (una línea de diálogo nueva cambia poco la pantalla
  entera, pero mucho la zona donde aparece). Compara con la imagen de la última lectura, así que los cambios
  lentos (fundidos, texto que se escribe letra a letra) también se detectan.
- Además, relee el texto **cada segundo** aunque no parezca cambiar nada.
- Todo se ajusta en *Ajustes → Traducción*: «Comprobar cambios cada», «Releer el texto siempre cada» (0 = solo al
  detectar cambios) y «Sensibilidad a cambios» (más bajo = detecta cambios más pequeños).

### Texto que se mueve, aparece o desaparece

En el modo «Encima del texto», un rastreador busca cada texto unas 30 veces por segundo alrededor de su última
posición:

- Si se **mueve**, la traducción se desliza con él (se dibuja a 60 fps y se adelanta un poco al movimiento).
- Si **desaparece** (se cierra el diálogo, pasa a la frase siguiente), la traducción se va en una décima de segundo.
- Mientras el juego **escribe** el texto letra a letra, la traducción provisional cambia como mucho una vez cada
  0,7 s, la completa espera un momento a que el texto termine y aparece «escribiéndose», con un fundido suave.
  Se puede desactivar en *Ajustes → Apariencia → Transiciones suaves*.

### El título del juego no se traduce

El logotipo del juego (y su nombre dentro de las frases) se deja tal cual. La app saca el nombre del título de la
ventana y de la búsqueda en internet, así que no hay que configurarlo.

### Fondo natural

En el modo «Encima del texto», la traducción no lleva un recuadro de color: la app copia el fondo que hay detrás
del texto (degradados, texturas, lo que se ve a través de un cuadro semitransparente), **borra las letras
originales** rellenando su hueco con lo que las rodea, y pinta la traducción encima. Fuera de las letras la copia
es idéntica al juego, así que no se nota el borde. Si el fondo tiene mucho dibujo, la letra lleva un contorno fino
para leerse bien. Se puede volver al recuadro en *Ajustes → Apariencia → «Fondo natural»*.

### La letra del juego

Con *Ajustes → Apariencia → «Imitar la letra del juego»*, la app compara cada estilo de texto del juego
(diálogos, menús…) con las fuentes instaladas en Windows —forma de las letras, grosor del trazo y anchura— y usa
la más parecida, con el mismo alto de letra y un espaciado que iguala el ancho. La búsqueda tarda unos segundos
la primera vez y se guarda por juego. No se «fabrica» una fuente con letras recortadas de la pantalla, porque
la traducción necesita letras que casi nunca salen en el original (á, ñ, ¿…) y quedaría a trozos.
Solo se usa una fuente si se parece de verdad (si no, la que usa el juego en casi todo, o la normal): un parecido
flojo daba letras raras (Rockwell o Bahnschrift para un texto normal).

### Lo ya visto no se vuelve a traducir

Cada frase traducida se guarda en tu PC (caché y memoria de frases de cada juego). Al volver a una pantalla:

- si el juego escribe otra vez una frase que ya salió, su traducción guardada aparece al momento y avanza al
  mismo ritmo que el texto del juego (sin traducción provisional ni peticiones al traductor);
- si el OCR lee alguna letra distinta («Von Karrna»), se reconoce la frase ya vista.

### Cinemáticas

En las cinemáticas el texto puede pasar demasiado rápido para leerlo, traducirlo y ponerlo a tiempo. Por eso,
cuando las frases cambian **sin que pulses ninguna tecla ni botón** (mover el ratón o los joysticks no cuenta), la
app guarda en tu PC un recorte de cada frase tal como sale, dónde sale, cuánto tarda en escribirse y en qué orden
van, y cómo era la pantalla unos segundos antes de que empezara. La próxima vez que pase esa cinemática:

- la app reconoce esos segundos de antes y se prepara (carga sus frases y mira la pantalla mucho más a menudo);
- cada frase se reconoce con sus primeras letras (sin esperar al OCR) y su traducción sale **entera de golpe**,
  así da tiempo a leerla mientras el juego aún la escribe;
- el texto en inglés se borra ya entero, también las letras que todavía no han salido, para que no se vea;
- la traducción se queda puesta mientras la frase siga en pantalla (el OCR solo comprueba, cada segundo, que es
  esa frase y no otra).

- Solo se mira **cuándo** pulsas algo, nunca qué tecla. Teclado, ratón y mandos XInput (Xbox, Steam Input).
- Los recortes se quedan en tu PC (carpeta de datos → `cinematicas`) y nunca se suben.
- Se puede desactivar en *Ajustes → Traducción → Recordar las cinemáticas*.

Mientras pasa una cinemática (las frases cambian sin que pulses nada) no se traduce cada trozo de la frase según
se va escribiendo («Anoche me» → «Anoche me fui a» → «Anoche me fui a dormir»): se ve que es la misma frase
creciendo y solo se traduce cuando deja de crecer. Aunque desaparezca antes de que dé tiempo a traducirla, se graba
igual. Si una cinemática pasa tan deprisa que no da tiempo a traducirla entera, la app guarda (en memoria, comprimidas)
las imágenes de los últimos minutos (4 como mucho, y hasta 150 MB). Cuando la cinemática termina (unos 15 s sin frases
nuevas), las repasa con calma, aunque el juego siga en movimiento: de cada frase lee solo la imagen en la que está
completa, y espera a que lleguen las traducciones. La próxima vez salen todas al instante. Lo grabado con versiones
anteriores se repasa la próxima vez que pase. Una escena sin texto en medio (menos de 45 s) no la parte en dos.

**La primera vez** no hay nada guardado, así que se vigilan las letras del cuadro de diálogo (sin OCR, casi no cuesta):
en cuanto dejan de salir se lee la frase entera, y si acaba en punto su traducción se pide ya. Suele salir alrededor de un
segundo después de que el juego termine de escribirla. Si la frase se va antes, o no da tiempo a leerla, se queda a un
lado (*frases rápidas a un lado*, Ctrl+Alt+F).

**Se graba imagen a imagen y se queda solo la frase completa.** Mientras pasa (o puede estar pasando) una
cinemática, la app guarda unas 15 imágenes por segundo con su propia captura, aparte de la lectura con OCR (que
tarda unas décimas y, entre lectura y lectura, una frase que estaba completa solo un momento no se veía nunca
entera). Siempre se guarda la imagen de justo antes de que una frase se vaya o cambie por otra: es la frase
completa. Al repasar, las versiones a medio escribir de una frase («Ayer fui…») se juntan con la completa («Ayer
fui a mi casa»): se borran (también su recorte) y en la cinemática queda solo la completa. Esto se hace también con
lo que ya estaba grabado de versiones anteriores. La próxima vez, en cuanto la frase empieza a salir, sale **la
traducción de la frase entera, de golpe**. Si dos frases empiezan igual («The night…», «Then the…»), se reconoce
la que coincide en más letras y, si empatan, la que toca en la cinemática.

**Lo que se graba es siempre el texto del juego.** En algunos juegos o modos de captura (captura de la pantalla
entera sin poder ocultar el overlay, «Mostrar en streams»…) la captura ve también nuestra traducción. Entonces:

- mientras se graba una cinemática, la traducción se pone **justo encima del cuadro, sin tapar el inglés**: así se
  graba la frase original entera y la siguiente frase, que sale en el mismo sitio, también se ve;
- lo que dibujamos nosotros no cuenta nunca: ni se graba como recorte ni el repaso lo lee como si fuera del juego;
- la próxima vez que pase la cinemática la traducción va **encima**, desde las primeras letras, y se mantiene lo
  que la frase duró en pantalla la otra vez (debajo de nuestra traducción ya no se puede ver el inglés), hasta que
  sale la siguiente;
- si pulsas un botón para avanzar, la app quita un instante su traducción para ver la frase nueva que hay debajo;
- una traducción nunca se mantiene sola: si la app solo ve su propio español (la frase se fue, te has ido a otra
  ventana), en unos segundos la quita y mira qué hay de verdad (si la frase sigue, vuelve al instante).

**Frases que pasan demasiado rápido** (activado por defecto): si una frase de diálogo desaparece antes de que dé
tiempo a leer su traducción, la traducción se queda en una franja libre de la pantalla (arriba si está libre) el tiempo
que falte: **1 s + 0,3 s por palabra** (unas 200 palabras por minuto), entre 2,5 y 12 s. Si la frase se fue antes de
traducirse, se traduce igual y sale ahí entera. Las opciones de los menús (cortas, sin punto final) y lo que sigue
en pantalla no se repiten ahí. Se activa o desactiva con la casilla «Frases rápidas» de la ventana principal o con
**Ctrl+Alt+F**.

**Cargos usados como nombre** («Boss» → «Jefa», «Captain» → «Capitana»): al traductor le llega como un nombre de
persona del mismo género, así que la frase sale bien concordada («fue invitada»), y luego se pone el cargo con su
artículo donde toca: «trabajas a las órdenes de la Jefa», «La Jefa fue invitada…», pero «Jefa, ¿me oyes?» o
«¿Me recibes, Jefa?» cuando se le habla. Con masculino también contrae: «del Comandante», «al Comandante».
El resto de traducciones fijas (nombres propios) van como glosario de DeepL.

**Panel de subtítulos** (*Ajustes → Apariencia*): las últimas frases traducidas se quedan un rato más, quietas a la
derecha, a la izquierda o abajo, para leerlas con calma aunque el juego vaya muy rápido.

### Carteles y textos del escenario

Por defecto solo se traduce la **interfaz** del juego: diálogos, menús, botones. Los carteles pintados en el fondo,
los rótulos en otro idioma (japonés en un juego que se traduce del inglés) o las palabras sueltas que no son del
idioma del juego se dejan como están. Para traducirlos también: *Ajustes → Traducción → Traducir también carteles,
fondos e imágenes del escenario*.

### Avisos de Steam, Discord, Xbox…

Los avisos de Steam («Fulano está jugando…», «¡Logro desbloqueado!», «Pulsa Mayús+Tab…») y de otros programas
(Discord, Xbox Game Bar, NVIDIA, EA, Ubisoft…) se dibujan dentro de la imagen del juego. La app los reconoce (frase
típica, corta, en una esquina) y los ignora: no se traducen, su recuadro se tapa mientras dura y no cuenta como un
cambio de pantalla. Si el aviso tapa parte de una frase del juego, se sigue usando la frase entera que había.

### Mucho texto en pantalla

- **Solo se relee lo que cambia:** si cambia una parte de la pantalla (una línea nueva en el chat, un número del
  HUD, un botón que se ilumina), solo se lee esa parte; lo demás se queda como se leyó, con su traducción. Con una
  pantalla llena de texto, leerla entera cuesta segundos; una zona, una fracción.
- **Scroll:** si una zona se desplaza (una web, el chat de un MMO que sube al llegar un mensaje, un registro), lo
  ya leído se mueve con ella sin volver a leerlo ni a traducirlo, y solo se lee lo que entra nuevo.
- **Chats:** cada mensaje («[Guild] Aldo: …», «Brina: …») es un texto aparte, aunque estén pegados y con la misma
  letra. Dos cosas una al lado de otra que el OCR lee como una sola línea (dos paneles, una tabla) se separan.
- **Releer por seguridad:** de vez en cuando se relee un tercio de la pantalla, igual que las zonas (leerla entera
  de golpe a veces la lee algo distinto y las traducciones cambiaban sin motivo).
- **Con «de golpe»:** la traducción local provisional ni se calcula (no se iba a ver) y las frases van directas a
  DeepL, en tandas grandes cuando hay muchas y empezando por lo de arriba de la pantalla. Si al releer se agrupan
  de otra forma unas líneas ya traducidas (dos líneas que ahora son un párrafo), siguen puestas hasta que llega la
  traducción nueva y se cambian de una vez.
- **Sin cinemáticas falsas:** con la pantalla llena de texto no se graban ni se reconocen cinemáticas (el chat que
  llega solo se tomaba por frases de una cinemática).
- **Texto pequeño (MMO, menús densos):** si hay mucho texto pequeño, se lee a resolución completa mientras siga
  habiéndolo.
- **Una frase, una traducción y una letra:** si el OCR lee la misma frase con alguna letra distinta, o los colores
  medidos cambian un poco, sigue siendo la misma frase: no se traduce otra vez ni cambia de letra.
- **Texto que ya está en español:** no se traduce ni se tapa. Si la captura llega a ver nuestras propias
  traducciones (algunos juegos a pantalla completa), se reconocen y no se vuelven a traducir.
- **Sin cambios a la vista:** con dos velocidades, la traducción rápida espera un momento (hasta 1 s) a la buena,
  para que no se vea cambiar una por otra.
- **Traducción de golpe** (*Ajustes → Apariencia*, activada por defecto): la traducción, su letra y su fondo se
  preparan sin verse y se ponen **una sola vez, todo a la vez**, cuando la traducción buena está lista. Mientras,
  se ve el texto original del juego y, si la espera dura algo, «Traduciendo…» en la esquina superior derecha (se
  puede quitar). Una vez puesta, ni el texto, ni la letra, ni el fondo vuelven a cambiar mientras la frase siga ahí,
  aunque el OCR la lea con alguna letra distinta. La primera vez que sale una frase puede verse en inglés un
  momento; las siguientes salen al instante desde el libro de traducciones.
- **Traducciones de lecturas rotas:** si el OCR lee mal una frase y la traducción sale con palabras sin sentido
  («Los Inspecting y los pbjects…»), no se pone: se espera a una lectura limpia. Los contadores de página («1/3»)
  y las letras de icono de tecla delante de la frase («D: …») se dejan fuera de la traducción.

### Teclas y palabras de colores dentro de las frases

- **Iconos de tecla** («…lo reunido con [Q], y luego lo conecto con [T].»): la frase se traduce entera, con la
  tecla en su sitio (DeepL la respeta), y el icono se dibuja dentro de la traducción. La voz lee «con Q».
- **Palabras de otro color** (pistas, conceptos clave): con DeepL, la palabra traducida sale del mismo color.
  Con otros traductores la frase sale entera de un color. Si el fondo es animado o semitransparente y solo
  algunas lecturas "ven" un color (o lo ven en palabras de relleno como «and» o «the»), se ignora.
- **Barras de controles** («[WASD] Move Cursor [ratón] Move Camera [Espacio] Check»): cada acción se traduce por
  separado y los iconos se quedan como están. Los nombres de tecla («Space», «Tab», «Esc») no se traducen.
- **Historial de conversación**: cada entrada (con su nombre al lado) se traduce aparte, sin juntarse con la de
  arriba.

### Traducciones de la comunidad

Lo que traduce cada jugador puede compartirse automáticamente (la app lo pregunta la primera vez; *Ajustes →
Comunidad*). Al empezar a jugar, la app descarga lo que otros ya tradujeron de ese juego y lo usa como una
fan-traducción: esas líneas aparecen al instante, sin traducir en directo.

- Del texto del juego solo se sube una **huella**, nunca el texto (el guion tiene derechos de autor).
- No se sube nada que parezca un dato personal (correos, enlaces, @usuarios, números largos).
- Las fan-traducciones hechas a mano mandan sobre las de la comunidad, y si traduces con DeepL o una IA no se
  usan las líneas que otros tradujeron con el traductor local (peores).
- El servidor está en `cloud/` (Cloudflare Worker + D1): ver `cloud/README.md` para publicarlo.

### Leer en voz alta (opcional)

En la ventana principal, **«Leer en voz alta»** (o **Ctrl+Alt+V**) lee los **diálogos** con las voces de Windows;
los menús y botones no se leen. Se puede leer:

- **la traducción**, o
- **el texto del juego tal cual, sin traducir** (accesibilidad: para quien no puede leer bien la pantalla). Se lee
  con voces del idioma del juego. Para solo leer, sin traducir nada, elige además el traductor «Sin traducir».

- Cada frase se lee una vez, cuando su traducción ya no cambia; si pasas a la siguiente, se corta la anterior.
- **Voz según quién habla**: el nombre del personaje (la placa encima del cuadro de diálogo) dice si es chica o
  chico. El género se averigua solo —Wikidata y el wiki del juego en Fandom— y se puede cambiar en
  *Voces de los personajes…*.
- **Voz neutra** si no se ve a nadie mover la boca mientras se escribe la frase (narración, pensamientos) o si no
  se sabe quién habla.
- Voces: en *Configuración de Windows → Hora e idioma → Voz* se pueden añadir más (para español de España,
  Helena y Laura son femeninas y Pablo masculina).

### Que se vea en Discord, OBS o grabaciones

Activa *Ajustes → Apariencia → «Mostrar las traducciones en streams, grabaciones y capturas»*.

- **Elige la ventana del juego**, no la pantalla entera. Así la app lee directamente el contenido de esa ventana
  con *Windows Graphics Capture* (la misma API que usan Discord y OBS), sin ver su propio overlay, y las
  traducciones pueden mostrarse a los espectadores en los dos modos.
- En Discord, comparte la **pantalla completa**: si compartes solo la aplicación del juego, Discord tampoco ve
  las ventanas que hay encima. En OBS, usa *Captura de pantalla* (*Display Capture*); *Captura de juego* solo ve
  el juego.
- Si capturas la pantalla entera con la app, solo funciona el modo panel (la app filtra su propio texto).
- Si un juego no admite la captura de ventana, la app vuelve a ocultar las traducciones del stream y lo avisa.

### Fondos animados, menús que se iluminan y texto girado

- Si el OCR vuelve a leer un texto que ya está traducido, la traducción se queda en su sitio: no se vuelve a
  traducir aunque el botón se ilumine, el fondo se mueva o una lectura salga peor («A Sir ang Tal?» por
  «A Strange Tale»).
- Con fondos con mucho ruido, el seguimiento rápido ya no mueve ni quita una traducción si no está seguro;
  y si un texto que dio por desaparecido lo sigue viendo el OCR, deja de quitarlo (lo decide el OCR).
- **Texto girado** (títulos en diagonal) y **vertical** (el lomo de un libro, un cartel en columna): la traducción
  se dibuja en la misma dirección y en el mismo sitio, con la letra ajustada para que quepa (más pequeña o más
  estrecha si hace falta).
- Las letras siempre se leen sobre el fondo real (nada de letras negras sobre una barra oscura). Las de un color vivo
  (rosa, rojo) se traducen y se respetan aunque tengan poco contraste de luz.
- La letra (fuente, tamaño y color) se elige una sola vez por frase, y el recuadro no se mueve por las pequeñas
  diferencias entre lecturas: la traducción no "tiembla".
- Las traducciones malas de botones guardadas con versiones anteriores («Check» → «¡A ver!») se piden otra vez.

### Grabar depuración (cuando algo falla en un juego)

Con la traducción en marcha, pulsa **● Grabar depuración** (o `Ctrl+Alt+D`), juega el trozo que falla y vuelve a
pulsarlo. En *Abrir carpeta de depuración* queda una carpeta con la fecha y la hora, con:

- `NNNN_juego.jpg`: lo que leyó el programa, con recuadros (verde: se traduce; azul: frase de cinemática reconocida;
  rojo: descartado, con el motivo: *corto*, *atenuado*, *escenario*, *nuestra traducción*, *aviso*);
- `NNNN_visto.jpg`: la misma imagen con las traducciones encima (lo que viste tú);
- `registro.txt`: por cada imagen, qué leyó el OCR, qué descartó y por qué, y qué tradujo;
- `resumen_NN.jpg`: hojas con 9 imágenes numeradas, para encontrar rápido el momento del fallo.

Guarda como mucho 5 imágenes por segundo, solo cuando la pantalla cambia, y se para sola a las 900.

Mientras graba, si ves algo raro pulsa **`Ctrl+Alt+M`**: esa imagen queda marcada. Además la app apunta sola lo que
se nota "raro" aunque pase poco: una traducción que **tarda** en salir (se ve el inglés), que **se mueve o salta**
estando ya puesta, que **cambia** de texto o que **se va y vuelve** enseguida. Todo eso, con el número de imagen,
queda en `resumen.txt`.
*Aplicación → Borrar lo aprendido de este juego* empieza de cero las cinemáticas grabadas y las frases ya vistas
(útil si se guardaron mal con una versión anterior). Las traducciones y el glosario no se tocan.

### Consejos

- Juega en **ventana sin bordes** (*borderless*). En pantalla completa exclusiva, Windows no deja dibujar nada encima.
- Si capturas la pantalla entera (o desactivas «Mostrar las traducciones en streams…»), el overlay se excluye de la
  captura (`WDA_EXCLUDEFROMCAPTURE`) para que el OCR no lea su propia traducción.
- **Japonés y coreano**: instala `winocr` (viene en `requirements-optional.txt`) y el paquete de idioma de Windows.
  En modo *Automático*, la app elige sola el mejor motor OCR para cada idioma.
- **DeepL** da mejor calidad: crea una clave gratuita en deepl.com/pro-api y pégala en *Ajustes → Traducción*.
- **Expresiones y frases hechas** ("his goose was cooked", "ace in the hole"): DeepL mejora con el contexto, pero
  quien mejor las capta es una IA (*Claude*, o *Groq*/*OpenRouter* gratis), que traduce como un localizador.

## Cómo funciona

```
captura (mss / PrintWindow) ─► ¿ha cambiado la imagen? ─► OCR (RapidOCR · Windows OCR · Tesseract)
     ─► unir líneas en párrafos ─► filtrar el HUD numérico ─► ¿el texto se repite en 2 lecturas?
     ─► caché SQLite ─► traductor (Google · DeepL · Argos · ninguno) ─► overlay que deja pasar los clics
```

- **Detección de cambios**: si la imagen no cambia, no se vuelve a pasar el OCR. Con un menú quieto, el consumo es casi nulo.
- **Estabilidad**: un texto solo se traduce cuando sale igual en N lecturas seguidas. Así los diálogos que aparecen
  letra a letra no generan decenas de traducciones a medias.
- **Memoria de lectura** (`a11y/ocr/memory.py`): con el mundo del juego en movimiento cambia toda la pantalla, pero casi
  todo el texto es el mismo. Solo se reconoce lo nuevo; lo ya leído se compara píxel a píxel, así que un contador que
  pasa de 3/12 a 4/12 sí se vuelve a leer. El lector usa 4 hilos de CPU como mucho, para no estorbar al juego.
- **Caché persistente** en `%APPDATA%\AriadnaGuide\translations.sqlite`: el texto repetido (menús, objetos, frases de los NPC)
  se traduce al instante, sin conexión y sin gastar cuota.
- La traducción se mantiene en pantalla unos segundos después de que el texto desaparezca del juego (es configurable),
  para que dé tiempo a terminar de leer.
- Prioridad baja del proceso para no restar FPS al juego.

## Estructura

```
a11y/
  __init__.py            nombre y versión
  __main__.py            arranque (python -m a11y)
  config.py              configuración JSON en %APPDATA%
  platform/win32.py      ctypes: ventanas, PrintWindow, overlay, atajos globales
  platform/input_remap.py  capa 3: ganchos de teclado y ratón en un proceso aparte
  onehand/               capa 3: acciones, perfiles, plantillas, motor, guía y antitrampas (sin Windows ni Qt)
  capture/               fuentes (pantallas/ventanas) y captura de la zona
  ocr/                   motores OCR y agrupación en párrafos
  translate/             traductores, caché SQLite y servicio
  glossary/              detección de términos, glosario por juego y protección al traducir
  layers/                registro de capas + capa 1 (pipeline y worker)
  ui/                    ventana principal, selector, overlay, zona, ajustes
tests/                   tests del pipeline y del glosario (python -m pytest -q)
```

Para añadir las capas 2 y 4: crea el módulo en `a11y/layers/`, márcalo como `available=True` en `LAYERS` y añade
su sección en `ui/main_window.py`.

## Limitaciones conocidas

- Solo se ha probado la lógica (OCR, agrupación, caché, interfaz) en Linux. Las partes exclusivas de Windows
  (lista de ventanas, PrintWindow, overlay excluido de la captura, atajos globales) están escritas, pero falta
  probarlas en un Windows real.
- El aprendizaje automático del glosario se basa en las mayúsculas, así que solo funciona con alfabetos latinos.
  En japonés, chino o coreano puedes añadir los términos a mano.
- RapidOCR viene con modelos de chino e inglés. Para otros alfabetos conviene usar Windows OCR.
- Con monitores de escalados distintos y una ventana repartida entre los dos, el modo *Encima del texto* puede desalinearse.
