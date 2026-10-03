# Fan-traducciones para Ariadna Guide

Este repositorio reúne traducciones hechas por fans que **Ariadna Guide** encuentra e instala desde la propia
app (*Fan-traducciones → Buscar*).

## Cómo publicar el repositorio

1. Crea un repositorio público en GitHub (por ejemplo `ariadna-fan-translations`) con el contenido de esta carpeta.
2. Copia `build_fan_index.py` y la carpeta `a11y/fan` del proyecto, o ejecuta el script desde el proyecto.
3. Cada vez que se añada un paquete, genera el índice:
   ```
   python build_fan_index.py --base-url https://raw.githubusercontent.com/<usuario>/<repo>/main/packs
   ```
4. En la app, añade esta dirección en *Fan-traducciones → Buscar → Repositorios*:
   `https://raw.githubusercontent.com/<usuario>/<repo>/main/index.json`.
   También puedes ponerla como repositorio por defecto en `a11y/config.py` (`FanConfig.registries`).

## Cómo contribuir con una fan-traducción

1. En Ariadna Guide, abre *Fan-traducciones → Crear / editar*. Juega con la traducción activada: cada texto que
   aparece se guarda con una traducción automática como borrador.
2. Revisa y corrige las líneas. Después, *Exportar .json…*.
3. Abre un *pull request* que añada `packs/<id>.json`. El nombre del archivo debe coincidir con su `id`.

## Formato

Lo describe `a11y/fan/pack.py`. En resumen: `format`, `id`, `name`, `game` (`title`, `process`, `wikidata`),
`source_lang`, `target_lang`, `authors`, `version`, `license`, `glossary` y `lines` (`src`/`tgt` o `h`/`tgt`).

## Sobre los derechos

Una fan-traducción contiene frases del juego original. Para no publicar el texto original, exporta sin
«Incluir el texto original»: así solo se guarda una huella (`h`) de cada línea. Ten en cuenta que entonces la app
solo la reconoce si el OCR la lee sin errores. Respeta las peticiones de retirada de los titulares de los derechos.
