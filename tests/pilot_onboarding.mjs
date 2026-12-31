import assert from "node:assert/strict"
import { createHmac, randomUUID } from "node:crypto"
import postgres from "npm:postgres@3.4.7"
import { handle, repository } from "../supabase/functions/miniapp/api.mjs"

const [schema] = Deno.args
const dsn = Deno.env.get("TEST_DATABASE_URL")
if (
  !/^test_[a-f0-9]{32}$/.test(schema) || !/^postgresql:\/\/tester@127\.0\.0\.1:[0-9]{1,5}\/testdb$/.test(dsn)
) {
  throw Error("Pilot fixture requires a disposable loopback schema.")
}
const profile = await new Response(Deno.stdin.readable).json()
const env = { token: randomUUID(), chat: "42", origin: "https://pilot.example.org" }
function launch(id) {
  const values = new URLSearchParams({
    user: JSON.stringify({ id, first_name: "Sample", is_bot: false }),
    query_id: randomUUID(),
    auth_date: String(Math.floor(Date.now() / 1000)),
  })
  values.sort()
  const body = Array.from(values, ([key, value]) => key + "=" + value).join("\n")
  const key = createHmac("sha256", "WebAppData").update(env.token).digest()
  values.set("hash", createHmac("sha256", key).update(body).digest("hex"))
  return values.toString()
}

const db = postgres(dsn, { max: 1, prepare: false, connect_timeout: 4 })
try {
  const query = repository(db, { schema })
  async function api(input, status = 200, user = 42, config = env) {
    // Pass a Request directly into the Edge handler. No HTTP server or fetch.
    const req = new Request("https://pilot.example.org/functions/v1/miniapp", {
      method: "POST",
      headers: { Origin: env.origin, "Content-Type": "application/json" },
      body: JSON.stringify({ init: launch(user), ...input }),
    })
    const result = await handle(req, config, query)
    assert.equal(result.status, status)
    assert.equal(result.headers.get("cache-control"), "private, no-store")
    return result.json()
  }

  const settings = { op: "settings" }
  const save = { op: "saveProfile", profile, revision: 0 }
  const archive = { op: "privacy", action: "export" }
  await api(settings, 401, 43)
  await api(save, 401, 43)
  await api({ ...settings, init: "unsigned" }, 401)
  // A valid signature and a changed Edge chat setting cannot take over the binding.
  await api(settings, 404, 43, { ...env, chat: "43" })
  const index = await api({ op: "index" })
  assert.equal(index.editable, true)
  assert.equal(index.mode, "basic")
  assert.equal(index.timezone, "UTC")
  assert.equal(index.onboarded, false)
  assert.deepEqual(index.batches, [])
  const fresh = await api(settings)
  assert.equal(fresh.revision, 0)
  assert.deepEqual(fresh.profile, {})
  assert.deepEqual(fresh.sources, [])
  assert.deepEqual(fresh.packs, ["singapore", "nus", "technology", "finance", "healthcare"])

  const weekly = { ...profile, frequency: "weekly" }
  await api({ ...save, profile: weekly }, 400)
  const initial = { ...profile, skills: ["CAD"] }
  assert.equal((await api({ ...save, profile: initial })).revision, 1)
  const stored = await api(settings)
  assert.deepEqual(stored.profile, initial)
  assert.equal(stored.onboarded, true)
  assert.equal(stored.timezone, profile.timezone)
  assert.equal(stored.revision, 1)
  await api({ ...save, profile: weekly, revision: 1 }, 400)
  assert.equal((await api({ ...save, revision: 1 })).revision, 2)
  assert.equal((await api({ ...save, profile: initial, revision: 1 }, 409)).conflict, true)
  const final = await api(settings)
  assert.deepEqual(final.profile, profile)
  assert.equal(final.profile.frequency, "off")
  assert.equal(final.revision, 2)
  await api(archive, 401, 43)
  const exported = await api(archive)
  assert.deepEqual(exported.profile, final.profile)
  assert.deepEqual(exported.items, [])
  assert.ok(!JSON.stringify(exported).includes(env.token))
} finally {
  await db.end()
}
