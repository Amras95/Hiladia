// Prueba del Worker con una base de datos SQLite en memoria que imita a D1.
//   node --test cloud/worker/test/        (Node 22 o posterior)
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { fakeD1 } from "./fake-d1.mjs";

const H1 = "a".repeat(20), H2 = "b".repeat(20);
const env = { DB: fakeD1(), ADMIN_TOKEN: "secreto" };
const call = (method, path, body, headers = {}) => worker.fetch(new Request(`https://x${path}`, {
  method, headers: { "content-type": "application/json", ...headers }, body: body ? JSON.stringify(body) : undefined,
}), env);
const game = { id: "gk12", title: "Ace Attorney Investigations Collection", process: "GK12.exe", qid: "Q126723238" };
const contrib = (client, lines) => call("POST", "/v1/contribute", { client, game, src: "en", tgt: "es", lines });

test("acepta líneas válidas y descarta las raras", async () => {
  const r = await contrib("0123456789abcdef", [
    { h: H1, t: "Bueno... hemos perdido.", e: "local" },
    { h: "no-es-una-huella", t: "x", e: "deepl" },
    { h: H2, t: "", e: "deepl" },
    { h: H2, t: "Opciones", e: "inventado" },
  ]);
  assert.equal((await r.json()).accepted, 1);
});

test("el paquete elige el mejor traductor y luego el más votado", async () => {
  await contrib("0123456789abcdef", [{ h: H1, t: "Bueno... perdimos.", e: "deepl" }]);
  await contrib("fedcba9876543210", [{ h: H1, t: "Bueno... perdimos.", e: "deepl" },
                                     { h: H2, t: "Opciones", e: "google" }]);
  await contrib("1111111111111111", [{ h: H1, t: "Pues hemos perdido.", e: "deepl" }]);
  const p = await (await call("GET", "/v1/pack/gk12/en/es")).json();
  assert.equal(p.format, "ariadna-fantranslation/1");
  const byH = Object.fromEntries(p.lines.map((l) => [l.h, l]));
  assert.equal(byH[H1].tgt, "Bueno... perdimos.");   // DeepL (no el local) y con 2 votos frente a 1
  assert.equal(byH[H1].v, 2);
  assert.equal(byH[H2].tgt, "Opciones");
  assert.ok(!JSON.stringify(p).includes("src\":\"Well"));  // nunca hay texto original
});

test("lista de juegos, privacidad y retirada por derechos de autor", async () => {
  const g = await (await call("GET", "/v1/games?tgt=es")).json();
  assert.equal(g.games[0].id, "gk12");
  assert.equal(g.games[0].lines, 2);
  assert.match(await (await call("GET", "/privacy")).text(), /huella/);
  assert.equal((await call("DELETE", "/v1/game/gk12")).status, 401);
  assert.equal((await call("DELETE", "/v1/game/gk12", null, { "x-admin-token": "secreto" })).status, 200);
  assert.equal((await call("GET", "/v1/pack/gk12/en/es")).status, 404);
});

test("límite diario por instalación", async () => {
  const lines = Array.from({ length: 500 }, (_, i) => ({ h: i.toString(16).padStart(20, "0"), t: `t${i}`, e: "local" }));
  let accepted = 0, status = 200;
  for (let i = 0; i < 15 && status === 200; i++) {
    const r = await contrib("2222222222222222", lines);
    status = r.status;
    if (status === 200) accepted += (await r.json()).accepted;
  }
  assert.equal(status, 429);
  assert.equal(accepted, 5000);
});
