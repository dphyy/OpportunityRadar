import assert from "node:assert/strict"
import { createHmac } from "node:crypto"
import { config, pilotHandler } from "../scripts/pilot_miniapp_server.ts"

const origin = "https://synthetic-pilot.trycloudflare.com"
const api = "/functions/v1/miniapp"
const values: Record<string, string> = {
  PILOT_MINI_ORIGIN: origin,
  PILOT_TELEGRAM_BOT_TOKEN: "42:" + "x".repeat(32),
  PILOT_CHAT_ID: "42",
  PILOT_PROJECT_REF: "a".repeat(20),
  PILOT_POOLER_HOST: "aws-0-ap-southeast-1.pooler.supabase.com",
  PILOT_DB_PASSWORD: "synthetic",
}
const { auth } = config((key) => values[key])
const files = new Map([
  ["/index.html", "demo"],
  ["/app.mjs", `const endpoint = "${origin}${api}"`],
  ["/.env", "forbidden"],
])
const request = (path: string, options?: RequestInit) =>
  new Request("http://127.0.0.1:8787" + path, options)

Deno.test("only dedicated settings and public Mini App files are accepted", async () => {
  for (const name of Object.keys(values)) {
    assert.throws(() => config((key) => key === name ? undefined : values[key]))
  }
  for (
    const bad of [
      origin + "/",
      origin + ".example.org",
      origin.replace("https:", "http:"),
      "https://user@synthetic-pilot.trycloudflare.com",
    ]
  ) {
    assert.throws(() => config((key) => key === "PILOT_MINI_ORIGIN" ? bad : values[key]))
  }
  const handler = pilotHandler(auth, () => assert.fail(), files)
  const page = await handler(request("/?batch=fixture"))
  assert.equal(await page.text(), "demo")
  assert.equal(page.headers.get("cache-control"), "no-store")
  assert.ok(page.headers.get("content-security-policy")?.includes("connect-src " + origin + ";"))
  const module = await handler(request("/app.mjs"))
  assert.match(module.headers.get("content-type")!, /^text\/javascript/)
  for (const path of ["/.env", "/_headers", "/scripts/pilot_miniapp_server.ts"]) {
    assert.equal((await handler(request(path))).status, 404)
  }
  assert.equal((await handler(request(api))).status, 403)
  const preflight = request(api, { method: "OPTIONS", headers: { origin } })
  assert.equal((await handler(preflight)).status, 204)
})

function signed(id: number) {
  const fields = new URLSearchParams({
    auth_date: String(Math.floor(Date.now() / 1000)),
    user: JSON.stringify({ id }),
  })
  const key = createHmac("sha256", "WebAppData").update(auth.token).digest()
  const body = Array.from(fields, ([k, v]) => k + "=" + v).join("\n")
  fields.set("hash", createHmac("sha256", key).update(body).digest("hex"))
  return fields.toString()
}

Deno.test("only signed owner operations can reach storage and pilot safeguards apply first", async () => {
  let calls = 0
  const handler = pilotHandler(auth, () => Promise.resolve({ calls: ++calls }), files)
  const post = (body: object, from = origin) =>
    handler(request(api, {
      method: "POST",
      headers: { origin: from, "content-type": "application/json" },
      body: JSON.stringify(body),
    }))
  const init = signed(42)
  const index = { init, op: "index" }
  assert.equal((await post(index, "https://other.example")).status, 403)
  assert.equal((await post({ ...index, init: signed(43) })).status, 401)
  assert.equal((await post({ ...index, init: "unsigned" })).status, 401)
  assert.equal((await post({ ...index, padding: "x".repeat(64_000) })).status, 413)
  for (const action of ["reset", "delete"]) {
    assert.equal((await post({ init, op: "privacy", action, confirm: action.toUpperCase() })).status, 400)
  }
  const save = { init, op: "saveProfile", revision: 0, profile: { version: 2, frequency: "off" } }
  assert.equal((await post({ ...save, activate: true })).status, 400)
  assert.equal((await post({ ...save, profile: { version: 2, frequency: "daily" } })).status, 400)
  assert.equal(calls, 0)
  assert.equal((await post(index)).status, 200)
  assert.equal((await post(save)).status, 200)
  assert.equal(calls, 2)
  for (let i = 0; i < 120; i++) {
    await handler(request(api, { method: "OPTIONS", headers: { origin } }))
  }
  assert.equal((await post(index)).status, 429)
  assert.equal(calls, 2)
})
