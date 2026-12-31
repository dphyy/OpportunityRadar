import postgres from "npm:postgres@3.4.7"
import { repository } from "../supabase/functions/miniapp/api.mjs"
import { preferences } from "../supabase/functions/miniapp/settings.mjs"
import { pages } from "../miniapp/feed.mjs"
import assert from "node:assert/strict"
const [schema] = Deno.args
if (!/^test_[a-f0-9]{32}$/.test(schema)) throw Error("Expected isolated test schema")
const url = new URL(Deno.env.get("TEST_DATABASE_URL"))
const socket = url.searchParams.get("host")
const connect = () =>
  postgres(socket ? "" : url.href, {
    max: 1,
    prepare: false,
    ...(socket?.startsWith("/")
      ? {
        host: socket,
        port: Number(url.searchParams.get("port")),
        user: Deno.env.get("USER"),
        database: url.pathname.slice(1),
      }
      : {}),
  })
const db = connect()
const calls = []
try {
  const repo = repository(db, { schema, sync: async (payload) => calls.push(payload) })
  const run = (input) => repo("owner", input)
  assert.equal(await run({ op: "index" }), null)
  await db`INSERT INTO ${db(schema)}.owner_binding(singleton,owner_hash) VALUES(true,'owner')`
  const { batches } = await run({ op: "index" })
  assert.equal(batches.length, 1)
  const { batch, total } = batches[0]
  assert.equal(total, 121)
  assert.equal(await repo("other", { op: "index" }), null)
  const rows = await pages(run, batch, total)
  const { id, revision } = rows[0]
  assert.equal(rows.length, 121)
  const raw = await db`SELECT v.snapshot,v.revision,r.token FROM ${db(schema)}.deliveries v JOIN ${
    db(schema)
  }.ratings r USING(opportunity) ORDER BY display_pos`
  assert.ok(
    raw.every((r, n) =>
      rows[n].title === r.snapshot.title && rows[n].url === r.snapshot.url && rows[n].position === n + 1
    ),
  )
  assert.equal(await run({ op: "detail", batch: crypto.randomUUID(), id }), null)
  const change = { op: "change", action: "yes", batch, id, revision, request: crypto.randomUUID() }
  assert.equal(await repo("other", change), null)
  assert.equal((await run(change)).state.rating, true)
  assert.equal((await run(change)).state.revision, 1)
  assert.equal(calls[0].message_id, 10)
  assert.equal((await run({ ...change, action: "pass" })).conflict, true)
  assert.equal(calls.length, 1)
  const old = await db`select * from ${db(schema)}.record_choice(10,${raw[0].token},100,'n',0)`
  assert.equal(old[0].verdict, true)
  await db`select * from ${db(schema)}.record_choice(10,${raw[0].token},101,'n',1)`
  const latest = await run({ op: "detail", id, batch })
  assert.equal(latest.rating, false)
  assert.equal(latest.revision, 2)
  assert.equal((await run({ ...change, revision: 1, request: crypto.randomUUID() })).conflict, true)
  const write = (action, rev) => run({ ...change, action, revision: rev, request: crypto.randomUUID() })
  assert.equal((await write("clear", 2)).state.rating, null)
  assert.equal((await write("save", 3)).state.saved, true)
  assert.equal((await write("interview", 4)).state.tracking, "interview")
  assert.equal((await write("unsave", 5)).state.tracking, "interview")
  assert.equal((await pages(run, "library"))[0].rating, null)
  assert.equal(await write("registered", 6), null)
  const readSettings = () => run({ op: "settings" })
  const example = {
    version: 2,
    timezone: "Asia/Singapore",
    ai_mode: "smart",
    experience: "early",
    countries: ["Singapore"],
    source_packs: ["singapore"],
    frequency: "off",
  }
  const saveProfile = { op: "saveProfile", profile: example, revision: 0 }
  assert.equal((await readSettings()).editable, false)
  assert.equal(await run(saveProfile), null)
  assert.equal(await repo("other", { op: "settings" }), null)
  await db`UPDATE ${db(schema)}.runtime_settings SET editable=true`
  await db`SELECT pg_advisory_lock(hashtext('sg-opportunity-bot'))`
  // Session locks are re-entrant, so emulate a collector on a distinct backend.
  const competing = connect()
  try {
    const another = repository(competing, { schema })
    assert.equal((await another("owner", saveProfile)).conflict, true)
  } finally {
    await db`SELECT pg_advisory_unlock(hashtext('sg-opportunity-bot'))`
    await competing.end()
  }
  const fresh = await readSettings()
  assert.equal(fresh.onboarded, false)
  assert.equal(fresh.revision, 0)
  assert.ok((await run({ ...saveProfile, profile: { ...example, frequency: "daily" } })).error)
  const saved = await run(saveProfile)
  assert.equal(saved.revision, 1)
  assert.equal((await run(saveProfile)).conflict, true)
  const onboarded = await readSettings()
  assert.equal(onboarded.onboarded, true)
  assert.deepEqual(onboarded.profile, example)
  assert.equal(onboarded.mode, "smart")
  assert.equal((await run({ op: "index" })).timezone, "Asia/Singapore")
  const resume = { ...saveProfile, revision: 1, profile: { ...example, frequency: "weekly" } }
  assert.ok((await run(resume)).error)
  assert.equal((await run({ ...resume, activate: true })).revision, 2)
  // Reproduce a direct SQL edit after the form read, while the Mini App owns
  // the advisory lock. The second connection does not use that lock.
  const editor = connect()
  try {
    const stale = await db.begin(async (tx) => {
      await tx`SET LOCAL search_path TO ${tx(schema)}`
      const racingRead = async (strings, ...values) => {
        const rows = await tx(strings, ...values)
        if (strings[0].includes("SELECT settings,revision FROM owner_profile")) {
          await editor`UPDATE ${editor(schema)}.owner_profile
            SET settings=jsonb_set(settings,'{interests}','["Design"]'::jsonb) WHERE singleton`
        }
        return rows
      }
      racingRead.json = tx.json
      return preferences(racingRead, true, { ...saveProfile, revision: 2 })
    })
    assert.deepEqual(stale, { conflict: true })
    const next = await readSettings()
    assert.equal(next.revision, 3)
    assert.deepEqual(next.profile.interests, ["Design"])
    assert.equal(next.profile.frequency, "weekly")
  } finally {
    await editor.end()
  }
  const source = fresh.sources[0].url
  const sourceChange = (action, url = source) => run({ op: "source", action, url })
  assert.ok((await sourceChange("disable")).ok)
  assert.ok((await readSettings()).sources.find((s) => s.url === source).disabled)
  assert.ok((await sourceChange("enable")).ok)
  assert.ok((await sourceChange("retry")).ok)
  const suggestion = "https://jobs.example.org/"
  await db`INSERT INTO ${
    db(schema)
  }.source_suggestions(url,parent,label) VALUES(${suggestion},${source},'Sample board')`
  assert.equal((await readSettings()).candidates[0].url, suggestion)
  assert.ok((await sourceChange("dismiss", suggestion)).ok)
  assert.equal((await readSettings()).candidates.length, 0)
  const privacy = (action, confirm) => run({ op: "privacy", action, confirm })
  assert.equal(await repo("other", { op: "privacy", action: "export" }), null)
  assert.equal(await repo("other", { op: "privacy", action: "delete", confirm: "DELETE" }), null)
  assert.ok((await privacy("delete", "reset")).error)
  await write("yes", 6)
  const archive = await privacy("export")
  assert.equal(archive.items.length, 121)
  assert.equal(archive.items[0].rating, true)
  assert.equal(archive.items[0].tracking, "interview")
  assert.ok(!JSON.stringify(archive).includes(raw[0].token))
  await db`INSERT INTO ${
    db(schema)
  }.learning_runs(kind,week,stage,decision,report) VALUES('internship','2030-12-01','rank','promote rank','{"rank_min":65}')`
  assert.equal(Number((await readSettings()).progress[0].rank_min), 65)
  assert.equal((await readSettings()).history[0].decision, "promote rank")
  assert.ok((await privacy("reset", "RESET")).ok)
  assert.equal((await readSettings()).history.length, 0)
  const reset = await privacy("export")
  assert.equal(reset.items[0].tracking, "interview")
  assert.equal(reset.items[0].rating, null)
  assert.ok((await privacy("delete", "DELETE")).ok)
  assert.equal((await readSettings()).onboarded, false)
  assert.equal((await run({ op: "index" })).batches.length, 0)
  assert.equal((await privacy("export")).items.length, 0)
  assert.equal(await repo("other", { op: "index" }), null)
  console.log(
    "Verified owner-bound onboarding, conflict handling, source controls, export, reset and deletion",
  )
  console.log("Verified 121 exact items, callback/app sync, access control, retry, save, tracking")
} finally {
  await db.end()
}
