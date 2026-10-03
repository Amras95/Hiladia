// Servidor local para probar la app sin publicar nada:  node test/serve.mjs 8787
// (y en Ajustes → Comunidad → Servidor: http://127.0.0.1:8787)
import { createServer } from "node:http";
import worker from "../src/index.js";
import { fakeD1 } from "./fake-d1.mjs";

const port = Number(process.argv[2] || 8787);
const env = { DB: fakeD1(process.argv[3] || ":memory:"), ADMIN_TOKEN: process.env.ADMIN_TOKEN || "" };
createServer(async (req, res) => {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const body = chunks.length ? Buffer.concat(chunks) : undefined;
  const r = await worker.fetch(new Request(`http://127.0.0.1:${port}${req.url}`,
    { method: req.method, headers: req.headers, body: ["GET", "HEAD"].includes(req.method) ? undefined : body }), env);
  res.writeHead(r.status, Object.fromEntries(r.headers));
  res.end(Buffer.from(await r.arrayBuffer()));
}).listen(port, "127.0.0.1", () => console.log(`listo en http://127.0.0.1:${port}`));
