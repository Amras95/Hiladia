# Servidor de la comunidad (Cloudflare Worker + D1)

Guarda las traducciones que comparten los jugadores y las sirve como un paquete de fan-traducción, para que
quien juegue después al mismo juego no tenga que traducir en directo.

**Del texto del juego solo se guarda una huella** (hash del texto normalizado), nunca el texto: el guion es del
estudio y no se publica. La app reconoce cada línea en pantalla calculando la misma huella.

## Publicarlo (una vez, ~10 minutos, plan gratuito de Cloudflare)

Hace falta Node.js 20 o posterior y una cuenta de Cloudflare.

```bat
cd cloud\worker
npm install
npx wrangler login
npx wrangler d1 create ariadna-comunidad
```

Copia el `database_id` que muestra el último comando en `wrangler.toml` y sigue:

```bat
npm run db:init
npx wrangler secret put ADMIN_TOKEN      (una contraseña larga: sirve para retirar un juego si lo piden)
npm run deploy
```

`wrangler deploy` muestra la dirección (`https://ariadna-comunidad.<tu-cuenta>.workers.dev`). Ponla en
`COMMUNITY_URL` de `a11y/cloud/community.py` (para que la tengan todas las instalaciones) o, para probar, en
*Ajustes → Comunidad → Servidor*. Si la quieres en tu dominio, añade una ruta en Cloudflare
(p. ej. `comunidad.orpheusbot.com`).

## Probarlo sin publicar nada

```bat
node cloud\worker\test\serve.mjs 8787
```

y en la app, *Ajustes → Comunidad → Servidor*: `http://127.0.0.1:8787`. Pruebas: `npm test` (en `cloud\worker`).

## API

| | |
|---|---|
| `POST /v1/contribute` | `{client, game:{id,title,process,qid}, src, tgt, lines:[{h, t, e}]}` — máx. 500 líneas por envío y 5000 al día por instalación |
| `GET /v1/pack/<juego>/<src>/<tgt>` | paquete `ariadna-fantranslation/1` con la mejor traducción de cada línea (mejor traductor y, a igualdad, más votos) |
| `GET /v1/games?tgt=es&q=…` | juegos con traducciones |
| `GET /privacy` | qué se guarda y para qué (se enlaza desde la app) |
| `DELETE /v1/game/<juego>` | cabecera `X-Admin-Token`: borra un juego entero (retirada por derechos de autor) |

## Límites del plan gratuito de D1

50 consultas por petición (cada envío usa 6), 500 MB de base de datos y unas 100.000 filas escritas al día en
total: de sobra para una beta. Si se queda corto, el plan de pago de Workers (5 $/mes) lo multiplica.

## Antes de abrirlo al público

- **Derechos de autor**: aunque no se publique el texto original, las traducciones de un juego comercial son una
  obra derivada. Ten a mano la retirada por juego (`DELETE /v1/game/…`) y una dirección de contacto en `/privacy`.
- **Privacidad (RGPD)**: compartir es opcional y la app lo pregunta la primera vez. El identificador es aleatorio,
  pero Cloudflare procesa las IP: menciónalo en la política de privacidad y pon el nombre del responsable.
