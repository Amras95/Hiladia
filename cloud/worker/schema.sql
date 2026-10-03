-- Traducciones compartidas por los jugadores (Cloudflare D1 / SQLite).
-- Del texto original del juego solo se guarda su HUELLA (h): el guion del juego no se publica.

CREATE TABLE IF NOT EXISTS games (
  game    TEXT PRIMARY KEY,         -- id del juego en la app (p. ej. el ejecutable: "gk12")
  title   TEXT NOT NULL DEFAULT '',
  process TEXT NOT NULL DEFAULT '',
  qid     TEXT NOT NULL DEFAULT '',  -- Wikidata
  updated INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS lines (
  game   TEXT NOT NULL,
  src    TEXT NOT NULL,             -- idioma del juego ("en")
  tgt    TEXT NOT NULL,             -- idioma de la traducción ("es")
  h      TEXT NOT NULL,             -- huella del texto original normalizado
  text   TEXT NOT NULL,             -- traducción
  engine TEXT NOT NULL DEFAULT '',  -- con qué se tradujo (deepl, claude, local…)
  rank   INTEGER NOT NULL DEFAULT 0, -- calidad del traductor (más alto = mejor)
  votes  INTEGER NOT NULL DEFAULT 0, -- jugadores distintos que han llegado a esta misma traducción
  first_seen INTEGER NOT NULL DEFAULT 0,
  last_seen  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (game, src, tgt, h, text)
);
CREATE INDEX IF NOT EXISTS lines_pack ON lines (game, src, tgt);

-- Quién ha votado cada traducción (id anónimo y aleatorio de la app), para no contar dos veces al mismo
CREATE TABLE IF NOT EXISTS votes (
  game TEXT NOT NULL, src TEXT NOT NULL, tgt TEXT NOT NULL, h TEXT NOT NULL, text TEXT NOT NULL,
  client TEXT NOT NULL,
  PRIMARY KEY (game, src, tgt, h, text, client)
);

-- Límite diario por instalación (evita abusos)
CREATE TABLE IF NOT EXISTS quota (
  client TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (client, day)
);
