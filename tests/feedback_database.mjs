import postgres from "npm:postgres@3.4.7"
import assert from "node:assert/strict"
import { recordOwned } from "../supabase/functions/feedback/handler.mjs"

const [schema] = Deno.args
if (!/^test_[a-f0-9]{32}$/.test(schema)) throw Error("Expected isolated test schema")
const db = postgres(Deno.env.get("TEST_DATABASE_URL"), { max: 1, prepare: false })
try {
  const [row] = await db`SELECT token FROM ${db(schema)}.ratings`
  const rate = recordOwned(db, "5", schema)
  assert.equal((await recordOwned(db, "6", schema)(10, row.token, 3, "y")).length, 0)
  assert.equal((await rate(11, row.token, 3, "y")).length, 0)
  const [saved] = await rate(10, row.token, 3, "y")
  assert.equal(saved.verdict, true)
  await db`UPDATE ${db(schema)}.digests SET owner_hash=NULL`
  assert.equal((await rate(10, row.token, 4, "n")).length, 0)
  const [rating] = await db`SELECT interested FROM ${db(schema)}.ratings`
  assert.equal(rating.interested, true)
} finally {
  await db.end()
}
