import assert from "node:assert/strict"
import { createHmac, randomUUID } from "node:crypto"
import { authenticate, handle, tags } from "../supabase/functions/miniapp/api.mjs"
import { preferences } from "../supabase/functions/miniapp/settings.mjs"
import { facts, pages, setZone, target, today, visible } from "../miniapp/feed.mjs"
const token = randomUUID(), chat = "42", origin = "https://app.example.org"
const now = Math.floor(Date.now() / 1000)
function sign(time = now, uid = 42) {
  const raw = new URLSearchParams({
    user: JSON.stringify({ id: uid, first_name: "Example" }),
    auth_date: String(time),
    query_id: "sample",
  })
  const secret = createHmac("sha256", "WebAppData").update(token).digest()
  raw.sort()
  const h = createHmac("sha256", secret).update([...raw].map(([k, v]) => k + "=" + v).join("\n")).digest(
    "hex",
  )
  raw.set("hash", h)
  return raw.toString()
}
const init = sign()
assert.ok(await authenticate(init, token, chat))
for (
  const bad of [
    sign(now - 7200),
    sign(now + 90),
    sign(now, 5),
    init.replace("sample", "changed"),
    init + "&user=bad",
  ]
) {
  assert.equal(await authenticate(bad, token, chat), false)
}
const request = (body, from = origin) =>
  new Request("https://service.example.org", {
    method: "POST",
    headers: { origin: from, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
let called = 0
const query = async () => {
  called++
  return {}
}
for (
  const test of [
    request({ init, op: "index" }, "https://attacker.example"),
    request({ op: "index" }),
    request({ init, op: "change", id: randomUUID(), batch: randomUUID(), action: "save" }),
    request({ init, op: "detail", id: [randomUUID()], batch: randomUUID() }),
    request({ init, op: "page", batch: "library", after: [randomUUID()] }),
  ]
) {
  assert.ok((await handle(test, { token, chat, origin }, query)).status >= 400)
}
assert.equal(called, 0)
const wrongType = request({ init, op: "index" })
wrongType.headers.set("content-type", "application/json-other")
assert.equal((await handle(wrongType, { token, chat, origin }, query)).status, 405)
const rejected = request({ init, op: "index" }, "https://other.example")
const notAllowed = await handle(rejected, { token, chat, origin }, query)
assert.equal(notAllowed.headers.get("cache-control"), "private, no-store")
assert.equal(notAllowed.headers.has("access-control-allow-origin"), false)
const ok = await handle(request({ init, op: "index" }), { token, chat, origin }, query)
assert.equal(ok.headers.get("cache-control"), "private, no-store")
assert.equal(called, 1)
for (
  const url of [
    "http://127.0.0.1",
    "javascript:alert()",
    "file:///example",
    "https://u:p@jobs.example",
    "https://localhost",
    "data:text/html,hi",
  ]
) assert.equal(target(url), "")
assert.equal(target("https://jobs.example/org"), "https://jobs.example/org")
const entry = {
  kind: "event",
  company: "Demo",
  title: "研究員 ".repeat(30),
  deadline: "2031-01-02",
  location: "Virtual",
  description: "Registration fee: S$25. Data workshop.",
}
Object.assign(entry, tags(entry))
assert.equal(entry.paid, true)
assert.equal(
  visible([entry], "研究員", { remote: true, topic: "Data & AI", soon: true }, "recommended", "2031-01-01")
    .length,
  1,
)
assert.equal(facts(entry, "2031-01-03").closed, true)
assert.equal(visible([entry], "", { status: "registered" }, "newest").length, 0)
await assert.rejects(
  pages(async () => ({ items: [{ id: "a", batch: "b" }, { id: "a", batch: "b" }], next: null }), "b", 2),
)
await assert.rejects(pages(async () => ({ items: [], next: null }), "b", 1))

setZone("Asia/Singapore")
assert.equal(today(new Date("2031-11-02T15:59Z")), "2031-11-02")
assert.equal(today(new Date("2031-11-02T16:00Z")), "2031-11-03")
setZone()
assert.equal(today(new Date("2031-12-31T16:00Z")), "2032-01-01")

// Validate authenticated settings before any database call.
const profile = {
  version: 2,
  frequency: "off",
  timezone: "Asia/Singapore",
  windows: [{ start: "2031-02", end: "2031-03-04" }],
}
for (
  const change of [
    { version: 3 },
    { frequency: null },
    { delivery_time: "25:01" },
    { graduation_year: "2031" },
    { experience: "advanced" },
    { experience: null },
    { full_time_jobs_only: "true" },
    { full_time_jobs_only: 1 },
    { full_time_jobs_only: null },
    { timezone: "Not/Real" },
    { windows: [{ start: "2031-02-29", end: "2031-04" }] },
    { ai_mode: "unknown" },
    { hobby: "example" },
    { keywords: "single" },
    { source_packs: ["unknown"] },
    { categories: [] },
    { source_packs: [] },
    { source_groups: [] },
    { custom_sources: ["https://user@jobs.example.org"] },
    { custom_sources: ["https://127.0.0.1/"] },
    { custom_sources: ["https://jobs.example.org/a?token=private"] },
    { custom_sources: ["https://jobs.example.org/../admin"] },
  ]
) {
  const bad = request({ init, op: "saveProfile", revision: 0, profile: { ...profile, ...change } })
  assert.equal((await handle(bad, { token, chat, origin }, query)).status, 400)
}
for (const action of ["delete", "reset"]) {
  assert.equal(
    (await handle(request({ init, op: "privacy", action }), { token, chat, origin }, query)).status,
    400,
  )
}
assert.equal(called, 1)
// Older saved profiles can omit experience and the new defaults.
for (const change of [
  {},
  { experience: "early", countries: ["Singapore"], source_packs: ["singapore"], ai_mode: "smart" },
  { experience: "any", source_packs: [], custom_sources: ["https://jobs.example.org/"] },
  { categories: ["job", "internship"], full_time_jobs_only: true, part_time: "only" },
  { categories: ["job"], full_time_jobs_only: false },
]) {
  const input = request({ init, op: "saveProfile", profile: { ...profile, ...change }, revision: 0 })
  assert.equal((await handle(input, { token, chat, origin }, query)).status, 200)
}

// Simulate a manual edit, creation or deletion between reading a form's revision and writing it.
async function saveAgainst(record, save, competing = false) {
  const sql = (parts, ...args) => {
    const text = parts.join("?")
    if (text.includes("pg_try_advisory_xact_lock")) return [{ acquired: true }]
    if (text.includes("FROM runtime_settings")) return [{ editable: true }]
    if (text.includes("FROM owner_profile")) return record ? [record] : []
    if (text.includes("FROM pg_timezone_names")) return [{}]
    if (text.includes("UPDATE owner_profile")) {
      assert.match(text, /WHERE singleton AND revision=\?/)
      assert.equal(args.at(-1), record.revision)
      return competing ? [] : [{ revision: record.revision + 1 }]
    }
    if (text.includes("INSERT INTO owner_profile")) {
      assert.match(text, /ON CONFLICT\(singleton\) DO NOTHING/)
      return competing ? [] : [{ revision: 1 }]
    }
    assert.equal(competing, false, "A rejected save must not update runtime settings")
    assert.match(text, /UPDATE runtime_settings/)
    return []
  }
  sql.json = (value) => value
  return preferences(sql, null, { op: "saveProfile", revision: record?.revision || 0, profile, ...save })
}
const legacy = { revision: 4, settings: { version: 2 } }
const daily = { profile: { ...profile, frequency: "daily" } }
assert.match((await saveAgainst(legacy, daily)).error, /Explicitly activate/)
assert.equal((await saveAgainst(legacy, { ...daily, activate: true })).revision, 5)
assert.equal((await saveAgainst(legacy, {}, true)).conflict, true)
assert.equal((await saveAgainst(null, {}, true)).conflict, true)
