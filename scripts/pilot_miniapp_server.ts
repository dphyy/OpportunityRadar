// Temporary single-owner host. The public proxy terminates HTTPS and forwards to loopback.
import postgres from "npm:postgres@3.4.7"
import { handle, repository } from "../supabase/functions/miniapp/api.mjs"

const api = "/functions/v1/miniapp"
const files = new Map([
  ["/index.html", "text/html"],
  ["/styles.css", "text/css"],
  ["/app.mjs", "text/javascript"],
  ["/feed.mjs", "text/javascript"],
  ["/settings.mjs", "text/javascript"],
])
const limit = 64_000
const hour = 60 * 60 * 1000

export function config(get = Deno.env.get) {
  const read = (name: string) => get("PILOT_" + name) ?? ""
  const origin = read("MINI_ORIGIN"), token = read("TELEGRAM_BOT_TOKEN"), chat = read("CHAT_ID")
  const project = read("PROJECT_REF"), host = read("POOLER_HOST"), password = read("DB_PASSWORD")
  if (
    !/^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com$/.test(origin) ||
    !/^[1-9]\d{0,15}:[A-Za-z0-9_-]{30,64}$/.test(token) ||
    !/^[1-9]\d{0,15}$/.test(chat) || !Number.isSafeInteger(Number(chat)) ||
    !/^[a-z0-9]{20}$/.test(project) ||
    !/^aws-\d+-[a-z]{2}(?:-[a-z]+)+-\d+\.pooler\.supabase\.com$/.test(host) ||
    !password || password.includes("\0")
  ) throw Error("Invalid private pilot configuration")
  return { auth: { origin, token, chat }, host, user: "postgres." + project, password }
}

type Auth = ReturnType<typeof config>["auth"]
type Input = { op: string; action?: string; activate?: boolean; profile?: { frequency?: string } }
type Query = (owner: string, input: Input) => Promise<unknown>

function deny(status: number) {
  return new Response(null, { status, headers: { "Cache-Control": "private, no-store" } })
}

// Bound the bytes before calling the shared handler, even on chunked requests.
async function bounded(request: Request) {
  if (!request.body || Number(request.headers.get("content-length")) > limit) return null
  const reader = request.body.getReader()
  const buffer = new Uint8Array(limit)
  let length = 0, expired = false
  const timer = setTimeout(() => {
    expired = true
    reader.cancel().catch(() => {})
  }, 5000)
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (expired) return null
      if (done) {
        return new Request(request.url, {
          method: "POST",
          headers: request.headers,
          body: buffer.subarray(0, length),
        })
      }
      if (value.length + length > limit) {
        await reader.cancel()
        return null
      }
      buffer.set(value, length)
      length += value.length
    }
  } finally {
    clearTimeout(timer)
    reader.releaseLock()
  }
}

function checkBuild(origin: string, assets: Map<string, string>) {
  if (!assets.get("/app.mjs")?.includes(`const endpoint = "${origin}${api}"`)) {
    throw Error("Rebuild the Mini App for this session")
  }
}

export function pilotHandler(auth: Auth, query: Query, assets: Map<string, string>) {
  checkBuild(auth.origin, assets)
  const csp =
    `default-src 'none'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; connect-src ${auth.origin}; base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org`
  const headers = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": csp,
  }
  const guarded = async (owner: string, input: Input) => {
    if (
      (input.op === "privacy" && input.action !== "export") ||
      (input.op === "saveProfile" && (input.activate || input.profile?.frequency !== "off"))
    ) {
      return { error: "This test keeps alerts off and disables data deletion and learning resets." }
    }
    return await query(owner, input)
  }
  // One owner behind a proxy. Never trust forwarded addresses to create rate-limit buckets.
  const started = performance.now()
  let since = started, requests = 0, pending = 0
  return async (request: Request) => {
    const now = performance.now()
    if (now - started >= hour) return deny(410)
    const url = new URL(request.url)
    if (url.pathname !== api) {
      const path = url.pathname === "/" ? "/index.html" : url.pathname
      const mime = files.get(path)
      if (!mime || !assets.has(path)) return deny(404)
      if (request.method !== "GET" && request.method !== "HEAD") return deny(405)
      return new Response(request.method === "HEAD" ? null : assets.get(path), {
        headers: { ...headers, "Content-Type": mime + "; charset=utf-8" },
      })
    }
    if (request.headers.get("origin") !== auth.origin) return deny(403)
    if (request.method !== "OPTIONS" && request.method !== "POST") return deny(405)
    if (now - since >= 60_000) {
      since = now
      requests = 0
    }
    if (++requests > 120 || pending >= 8) return deny(429)
    pending++
    try {
      const checked = request.method === "POST" ? await bounded(request) : request
      return checked ? await handle(checked, auth, guarded) : deny(413)
    } catch {
      return deny(503)
    } finally {
      pending--
    }
  }
}

export function database(conf: ReturnType<typeof config>, ca: string) {
  // postgres.js checks these two optional variables even with explicit credentials.
  if (Deno.env.get("PGAPPNAME") || Deno.env.get("PGTARGETSESSIONATTRS")) {
    throw Error("Unexpected PG settings")
  }
  const options = {
    host: conf.host,
    port: 5432,
    user: conf.user,
    password: conf.password,
    database: "postgres",
    ssl: { ca, servername: conf.host, rejectUnauthorized: true },
    max: 2,
    prepare: false,
    idle_timeout: 10,
    connect_timeout: 10,
    max_lifetime: 300,
    max_pipeline: 1,
    backoff: false,
    keep_alive: 30,
    debug: false,
    fetch_types: true,
    publications: "alltables",
    target_session_attrs: undefined,
    onnotice: () => {},
  }
  return postgres(options)
}

let stage: "config" | "build" | "database" | "owner" | "start" = "config"

async function main() {
  const check = Deno.args[0] === "--check"
  if (Deno.args.length > Number(check)) throw Error("Unknown pilot arguments")
  const conf = config((name) => check && name === "PILOT_CHAT_ID" ? "1" : Deno.env.get(name))
  let owner: string
  if (check) {
    owner = Deno.env.get("PILOT_OWNER_HASH") ?? ""
    if (!/^[a-f0-9]{64}$/.test(owner)) throw Error("Invalid owner")
  } else {
    // The live session cannot substitute a supplied hash for the verified private chat.
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(conf.auth.chat))
    owner = Array.from(new Uint8Array(hash), (v) => v.toString(16).padStart(2, "0")).join("")
  }
  stage = "build"
  const assets = new Map<string, string>()
  for (const path of files.keys()) {
    assets.set(path, await Deno.readTextFile(new URL("../miniapp/dist" + path, import.meta.url)))
  }
  checkBuild(conf.auth.origin, assets)
  stage = "database"
  const ca = await Deno.readTextFile(new URL("./certs/supabase-prod-ca-2021.crt", import.meta.url))
  const db = database(conf, ca)
  try {
    const ready = await db`SELECT 1 FROM opportunity_bot.owner_binding b
      JOIN opportunity_bot.runtime_settings s USING (singleton)
      WHERE b.singleton AND b.owner_hash=${owner} AND s.editable`
    stage = "owner"
    if (ready.length !== 1) throw Error("Pilot owner unavailable")
    const query = repository(db)
    const state = await query(owner, { op: "settings" })
    const home = await query(owner, { op: "index" })
    if (!state?.editable || state.profile?.frequency !== "off" || !home?.onboarded || !home.batches?.length) {
      throw Error("A paused owner and an existing delivery are required")
    }
    const page = await query(owner, { op: "page", batch: home.batches[0].batch })
    if (!page?.items?.length) throw Error("Empty feed")
    if (check) return
    stage = "start"
    let loaded = false
    const handler = pilotHandler(conf.auth, async (binding, input) => {
      const result = await query(binding, input)
      if (!loaded && input.op === "page" && result?.items?.length) {
        loaded = true
        console.log("Owner loaded a private page.")
      }
      return result
    }, assets)
    const server = Deno.serve({
      hostname: "127.0.0.1",
      port: 8787,
      onListen: () => {},
      onError: () => deny(503),
      signal: AbortSignal.timeout(hour),
    }, handler)
    await server.finished
  } finally {
    await db.end({ timeout: 2 })
  }
}

if (import.meta.main) {
  try {
    await main()
  } catch {
    console.error("Private Mini App failed at " + stage)
    Deno.exit(1)
  }
}
