// Tiny HTTP wrapper around `tradingagents -p "<question>" --json` for the desk.
//   GET  /health  -> {ok, configured, model}
//   POST /ask     {question, timeLimit?}  -> {ok, answer, usage, durationMs, events} | {ok:false, error, events}
//   `events` is the whole JSON event stream (tool calls, tool results, sources), capped at 300 kB, so the desk
//   can keep the transcript and check it for look-ahead.
// One question at a time (the server is small); others wait in line. No auth: the port is only on the
// desk's private Docker network. The model comes from TRADINGAGENTS_BASE_URL / _MODEL / _MODEL_API_KEY.
import { createServer } from "node:http";
import { spawn } from "node:child_process";

const PORT = Number(process.env.PORT || 8790);
const configured = () => Boolean(process.env.TRADINGAGENTS_MODEL && (process.env.TRADINGAGENTS_BASE_URL || process.env.TAURIC_API_KEY));
let queue = Promise.resolve();

function ask(question, timeLimit) {
  return new Promise((resolve) => {
    const args = ["-p", question, "--json", "--limit", `question.time=${timeLimit}`, "--limit", "question.tokens=400000"];
    const model = process.env.TRADINGAGENTS_BASE_URL ? `openai-compatible/${process.env.TRADINGAGENTS_MODEL}` : process.env.TRADINGAGENTS_MODEL;
    if (model) args.push("--model", model);
    const child = spawn("tradingagents", args, { env: process.env, stdio: ["ignore", "pipe", "pipe"] });
    let buf = "", err = "", done = null, events = [], size = 0;
    const CAP = 300_000;
    child.stdout.on("data", (d) => {
      buf += d;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 1);
        if (size + line.length <= CAP) { events.push(line); size += line.length + 1; }
        try {
          const env = JSON.parse(line);
          if (env?.event?.type === "turn.completed" && !env.parent) done = env.event;
        } catch { /* not JSON */ }
      }
    });
    child.stderr.on("data", (d) => { err = (err + d).slice(-2000); });
    child.on("close", (code) => {
      const truncated = size >= CAP;
      if (done?.answer) resolve({ ok: true, answer: done.answer, usage: done.usage, durationMs: done.durationMs, events, truncated });
      else resolve({ ok: false, error: (err.trim() || `exit ${code}`).slice(-500), events, truncated });
    });
  });
}

function body(req) {
  return new Promise((resolve) => {
    let s = "";
    req.on("data", (d) => { s += d; if (s.length > 20000) req.destroy(); });
    req.on("end", () => { try { resolve(JSON.parse(s || "{}")); } catch { resolve({}); } });
  });
}

createServer(async (req, res) => {
  const send = (code, obj) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(obj)); };
  if (req.method === "GET" && req.url === "/health") return send(200, { ok: true, configured: configured(), model: process.env.TRADINGAGENTS_MODEL || null });
  if (req.method === "POST" && req.url === "/ask") {
    if (!configured()) return send(503, { ok: false, error: "No model configured (TRADINGAGENTS_MODEL and a base URL or Tauric key)." });
    const { question, timeLimit } = await body(req);
    if (typeof question !== "string" || question.length < 10 || question.length > 4000) return send(400, { ok: false, error: "question required" });
    const job = queue.then(() => ask(question, /^\d+m$/.test(timeLimit || "") ? timeLimit : "8m"));
    queue = job.catch(() => {});
    return send(200, await job);
  }
  send(404, { ok: false, error: "not found" });
}).listen(PORT, "0.0.0.0", () => console.log(`tradingagents service on :${PORT}`));
