// Ariadna Guide · traducciones de la comunidad (Cloudflare Worker + D1)
//
//   POST /v1/contribute            la app sube lo que ha traducido (huella del original + traducción)
//   GET  /v1/pack/:game/:src/:tgt  paquete con la mejor traducción de cada línea (formato de fan-traducción)
//   GET  /v1/games?tgt=es          juegos con traducciones en ese idioma
//   GET  /privacy                  qué se guarda y para qué
//   DELETE /v1/game/:game          (con X-Admin-Token) borra un juego entero: retirada por derechos de autor

const MAX_LINES_PER_REQUEST = 500;
const MAX_LINES_PER_DAY = 5000;   // por instalación (D1 gratis: 100.000 filas escritas al día en total)
const MAX_TEXT = 600;
const ENGINE_RANK = { manual: 5, fan: 5, claude: 4, deepl: 4, "deepl-ctx": 4, llm: 3, microsoft: 3,
                      google: 2, local: 1, argos: 1 };
const ID_RE = /^[a-z0-9][a-z0-9._-]{0,80}$/;
const LANG_RE = /^[a-z]{2,3}(-[A-Za-z]{2,4})?$/;
const HASH_RE = /^[0-9a-f]{20}$/;
const CLIENT_RE = /^[0-9a-f-]{16,64}$/;

const PRIVACY = `Ariadna Guide · traducciones de la comunidad

Si activas "Compartir mis traducciones", la app envía, de los textos de los juegos que traduces:
  - una huella (hash) de cada texto original, que no permite publicar el texto del juego,
  - su traducción y con qué traductor se hizo,
  - el nombre del juego y los idiomas,
  - un identificador aleatorio de tu instalación (no tu nombre, ni tu cuenta, ni tu equipo).
No se envían capturas de pantalla, ni textos que parezcan datos personales (correos, enlaces, números largos).
Sirve para que otras personas puedan usar esas traducciones sin traducir en directo.
Puedes desactivarlo cuando quieras en Ajustes → Comunidad. Para borrar datos o pedir la retirada de un juego,
escribe al responsable del servicio.
`;

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": "*", ...extra },
  });
}

function bad(msg, status = 400) {
  return json({ error: msg }, status);
}

function cleanGame(g) {
  if (!g || typeof g !== "object") return null;
  const id = String(g.id || "").toLowerCase().trim();
  if (!ID_RE.test(id)) return null;
  return {
    id,
    title: String(g.title || "").slice(0, 200),
    process: String(g.process || "").slice(0, 120),
    qid: /^Q\d{1,12}$/.test(String(g.qid || "")) ? String(g.qid) : "",
  };
}

async function contribute(request, env) {
  let body;
  try {
    body = await request.json();
  } catch {
    return bad("JSON no válido");
  }
  const client = String(body.client || "");
  const game = cleanGame(body.game);
  const src = String(body.src || ""), tgt = String(body.tgt || "");
  if (!CLIENT_RE.test(client)) return bad("falta el identificador de la instalación");
  if (!game) return bad("juego no válido");
  if (!LANG_RE.test(src) || !LANG_RE.test(tgt)) return bad("idiomas no válidos");
  const lines = Array.isArray(body.lines) ? body.lines.slice(0, MAX_LINES_PER_REQUEST) : [];
  const valid = [];
  for (const ln of lines) {
    const h = String(ln?.h || ""), text = String(ln?.t || "").trim(), engine = String(ln?.e || "");
    if (!HASH_RE.test(h) || !text || text.length > MAX_TEXT) continue;
    if (!(engine in ENGINE_RANK)) continue;
    valid.push({ h, text, engine, rank: ENGINE_RANK[engine] });
  }
  if (!valid.length) return json({ accepted: 0 });

  const day = new Date().toISOString().slice(0, 10);
  const used = await env.DB.prepare("SELECT n FROM quota WHERE client = ? AND day = ?").bind(client, day).first();
  const left = MAX_LINES_PER_DAY - (used ? used.n : 0);
  if (left <= 0) return bad("límite diario alcanzado", 429);
  const take = valid.slice(0, left);
  const now = Math.floor(Date.now() / 1000);

  // Todas las líneas van en UN parámetro JSON (D1 gratis: 50 consultas por petición y 100 parámetros por consulta)
  const payload = JSON.stringify(take.map((ln) => ({ h: ln.h, t: ln.text, e: ln.engine, r: ln.rank })));
  const stmts = [
    env.DB.prepare(`INSERT INTO games (game, title, process, qid, updated) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (game) DO UPDATE SET
                      title = CASE WHEN excluded.title != '' THEN excluded.title ELSE games.title END,
                      process = CASE WHEN excluded.process != '' THEN excluded.process ELSE games.process END,
                      qid = CASE WHEN excluded.qid != '' THEN excluded.qid ELSE games.qid END,
                      updated = excluded.updated`)
      .bind(game.id, game.title, game.process, game.qid, now),
    env.DB.prepare(`INSERT INTO quota (client, day, n) VALUES (?, ?, ?)
                    ON CONFLICT (client, day) DO UPDATE SET n = quota.n + excluded.n`)
      .bind(client, day, take.length),
    env.DB.prepare(`INSERT INTO lines (game, src, tgt, h, text, engine, rank, votes, first_seen, last_seen)
                    SELECT ?1, ?2, ?3, json_extract(value, '$.h'), json_extract(value, '$.t'),
                           json_extract(value, '$.e'), json_extract(value, '$.r'), 0, ?4, ?4
                    FROM json_each(?5) WHERE true
                    ON CONFLICT (game, src, tgt, h, text) DO UPDATE SET
                      last_seen = excluded.last_seen,
                      rank = MAX(lines.rank, excluded.rank),
                      engine = CASE WHEN excluded.rank > lines.rank THEN excluded.engine ELSE lines.engine END`)
      .bind(game.id, src, tgt, now, payload),
    env.DB.prepare(`INSERT OR IGNORE INTO votes (game, src, tgt, h, text, client)
                    SELECT ?1, ?2, ?3, json_extract(value, '$.h'), json_extract(value, '$.t'), ?4
                    FROM json_each(?5)`)
      .bind(game.id, src, tgt, client, payload),
    env.DB.prepare(`UPDATE lines SET votes = (SELECT COUNT(*) FROM votes v WHERE v.game = lines.game
                      AND v.src = lines.src AND v.tgt = lines.tgt AND v.h = lines.h AND v.text = lines.text)
                    WHERE game = ?1 AND src = ?2 AND tgt = ?3 AND EXISTS (
                      SELECT 1 FROM json_each(?4) j
                      WHERE json_extract(j.value, '$.h') = lines.h AND json_extract(j.value, '$.t') = lines.text)`)
      .bind(game.id, src, tgt, payload),
  ];
  await env.DB.batch(stmts);
  return json({ accepted: take.length });
}

async function pack(env, gameId, src, tgt) {
  if (!ID_RE.test(gameId) || !LANG_RE.test(src) || !LANG_RE.test(tgt)) return bad("parámetros no válidos");
  const game = await env.DB.prepare("SELECT * FROM games WHERE game = ?").bind(gameId).first();
  if (!game) return bad("todavía no hay traducciones de este juego", 404);
  // La mejor traducción de cada línea: la de mejor traductor y, a igualdad, la que más jugadores comparten
  const { results } = await env.DB.prepare(
    `SELECT h, text, engine, votes FROM (
       SELECT h, text, engine, votes,
              ROW_NUMBER() OVER (PARTITION BY h ORDER BY rank DESC, votes DESC, last_seen DESC) AS pos
       FROM lines WHERE game = ? AND src = ? AND tgt = ?)
     WHERE pos = 1`).bind(gameId, src, tgt).all();
  if (!results.length) return bad("todavía no hay traducciones de este juego en ese idioma", 404);
  const lang = tgt.split("-")[0];
  return json({
    format: "ariadna-fantranslation/1",
    id: `comunidad-${gameId}-${lang}`.slice(0, 80),
    name: "Traducciones de la comunidad",
    game: { title: game.title, process: game.process ? [game.process] : [], wikidata: game.qid },
    source_lang: src, target_lang: tgt,
    authors: ["Comunidad de Ariadna Guide"], version: String(game.updated),
    license: "", url: "",
    community: true,
    glossary: [],
    lines: results.map((r) => ({ h: r.h, tgt: r.text, e: r.engine, v: r.votes })),
  }, 200, { "cache-control": "public, max-age=900" });
}

async function games(env, url) {
  const tgt = url.searchParams.get("tgt") || "";
  const q = `%${(url.searchParams.get("q") || "").toLowerCase()}%`;
  const { results } = await env.DB.prepare(
    `SELECT g.game AS id, g.title, l.src, l.tgt, COUNT(DISTINCT l.h) AS lines
     FROM games g JOIN lines l ON l.game = g.game
     WHERE (? = '' OR l.tgt = ? OR l.tgt LIKE ? || '-%') AND (LOWER(g.title) LIKE ? OR g.game LIKE ?)
     GROUP BY g.game, l.src, l.tgt ORDER BY lines DESC LIMIT 200`).bind(tgt, tgt, tgt, q, q).all();
  return json({ games: results });
}

async function removeGame(request, env, gameId) {
  const token = request.headers.get("x-admin-token") || "";
  if (!env.ADMIN_TOKEN || token !== env.ADMIN_TOKEN) return bad("no autorizado", 401);
  await env.DB.batch([
    env.DB.prepare("DELETE FROM votes WHERE game = ?").bind(gameId),
    env.DB.prepare("DELETE FROM lines WHERE game = ?").bind(gameId),
    env.DB.prepare("DELETE FROM games WHERE game = ?").bind(gameId),
  ]);
  return json({ removed: gameId });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
    try {
      if (request.method === "OPTIONS") {
        return new Response(null, { headers: { "access-control-allow-origin": "*",
          "access-control-allow-methods": "GET, POST", "access-control-allow-headers": "content-type" } });
      }
      if (request.method === "POST" && url.pathname === "/v1/contribute") return await contribute(request, env);
      if (request.method === "GET" && parts[0] === "v1" && parts[1] === "pack" && parts.length === 5) {
        return await pack(env, parts[2], parts[3], parts[4]);
      }
      if (request.method === "GET" && url.pathname === "/v1/games") return await games(env, url);
      if (request.method === "DELETE" && parts[0] === "v1" && parts[1] === "game" && parts.length === 3) {
        return await removeGame(request, env, parts[2]);
      }
      if (request.method === "GET" && (url.pathname === "/privacy" || url.pathname === "/")) {
        return new Response(PRIVACY, { headers: { "content-type": "text/plain; charset=utf-8" } });
      }
      return bad("no encontrado", 404);
    } catch (err) {
      return bad(`error del servidor: ${err.message}`, 500);
    }
  },
};
