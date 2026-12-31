import { preferences, settingsError } from "./settings.mjs"
import { keyboard } from "../feedback/handler.mjs"

const encoder = new TextEncoder()
const uuid = (value) =>
  typeof value === "string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/.test(value)
const hex = (data) => Array.from(new Uint8Array(data), (x) => x.toString(16).padStart(2, "0")).join("")
async function key(bytes) {
  return crypto.subtle.importKey("raw", bytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"])
}

export async function authenticate(raw, token, owner, now = Date.now() / 1000) {
  if (typeof raw !== "string" || raw.length > 12000 || !token || !/^[1-9]\d*$/.test(owner)) return false
  const fields = new URLSearchParams(raw), hash = fields.get("hash")
  if (!/^[0-9a-f]{64}$/.test(hash) || new Set(fields.keys()).size !== fields.size) return false
  fields.delete("hash")
  fields.sort()
  const payload = Array.from(fields, ([k, v]) => k + "=" + v).join("\n")
  const secret = await crypto.subtle.sign(
    "HMAC",
    await key(encoder.encode("WebAppData")),
    encoder.encode(token),
  )
  if (
    !await crypto.subtle.verify(
      "HMAC",
      await key(secret),
      Uint8Array.from(hash.match(/../g), (x) => parseInt(x, 16)),
      encoder.encode(payload),
    )
  ) return false
  const ts = Number(fields.get("auth_date"))
  if (!Number.isSafeInteger(ts) || ts > now + 30 || now - ts > 3600) return false
  try {
    const user = JSON.parse(fields.get("user"))
    if (!Number.isSafeInteger(user.id) || String(user.id) !== owner || user.is_bot) return false
    return hex(await crypto.subtle.digest("SHA-256", encoder.encode(owner)))
  } catch {
    return false
  }
}

export async function handle(request, env, query) {
  const origin = request.headers.get("Origin")
  if (!origin || origin !== env.origin || !origin.startsWith("https://")) {
    return new Response(null, { status: 403, headers: { "Cache-Control": "private, no-store" } })
  }
  const headers = {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "content-type",
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Vary": "Origin",
  }
  const respond = (body, status = 200) => Response.json(body, { headers, status })
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers })
  if (
    request.method !== "POST" ||
    request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json"
  ) {
    return respond({}, 405)
  }
  try {
    const text = await request.text()
    if (text.length > 64000) return respond({}, 413)
    let input
    try {
      input = JSON.parse(text)
    } catch {
      return respond({}, 400)
    }
    const owner = await authenticate(input?.init, env.token, env.chat)
    if (!owner) return respond({}, 401)
    const { op, batch, id, after = 0 } = input
    if (
      !["index", "page", "detail", "change", "settings", "saveProfile", "source", "privacy"].includes(op) ||
      (op === "page" && !(uuid(batch) || batch === "library")) ||
      (["detail", "change"].includes(op) && (!uuid(id) || !uuid(batch))) ||
      (batch === "library" ? after !== 0 && !uuid(after) : !Number.isSafeInteger(after) || after < 0)
    ) return respond({}, 400)
    if (
      op === "change" &&
      (!uuid(input.request) || !Number.isSafeInteger(input.revision) || input.revision < 0 ||
        ![
          "yes",
          "pass",
          "clear",
          "save",
          "unsave",
          "applied",
          "interview",
          "offer",
          "rejected",
          "withdrawn",
          "registered",
          "attended",
          "reset",
        ].includes(input.action))
    ) return respond({}, 400)
    const error = settingsError(input)
    if (error) return respond({ error }, 400)
    const result = await query(owner, input)
    if (!result) return respond({}, 404)
    if (result.conflict) return respond(result, 409)
    if (result.error) return respond(result, 400)
    return respond(result)
  } catch {
    return respond({}, 503)
  }
}

export function tags(snapshot) {
  const text = [snapshot.title, snapshot.description, snapshot.employment, snapshot.location, snapshot.note]
    .join(" ")
  const topics = Object.entries({
    "Data & AI": /\b(data|analytics|artificial intelligence|ML|AI|machine learning|deep learning)\b/i,
    "Quant": /\b(quant\w*|trading|markets?|derivatives)\b/i,
    "Finance": /\b(bank\w*|invest\w*|finance|equities|asset management)\b/i,
    "Fintech": /\b(fintech|payments?|blockchain|digital banking)\b/i,
    "Engineering": /\b(engineer\w*|developer|software)\b/i,
    "Insights": /\b(insights?|discover\w*|academy|launchpad|possibilities)\b/i,
    "Competitions": /\b(hackathon|competition|datathon|challenge)\b/i,
  }).filter(([, pattern]) => pattern.test(text)).map(([name]) => name)
  return {
    topics,
    part: /\bpart[ -]time\b/i.test(text) && !/\b(no|not|without) part[ -]time/i.test(text),
    remote: /\b(remote|online|virtual|hybrid)\b/i.test([snapshot.location, snapshot.title].join(" ")),
    paid: snapshot.kind === "event" &&
      (/paid delegate pass|SGD [1-9][\d,]* delegate pass/i.test(text) ||
        /\b(paid event|admission fee|ticket price|registration fee)\s*[:\-]?\s*(?:SGD|S?\$)\s*[1-9]/i.test(
          text,
        )),
  }
}

function card(r, detail) {
  const s = r.snapshot
  const fields = [
    "category",
    "title",
    "company",
    "location",
    "intake",
    "date",
    "deadline",
    "note",
    "url",
    "official",
  ]
  if (detail) fields.push("description", "source", "employment")
  const clean = (obj) => {
    const output = Object.fromEntries(fields.map((k) => [k, obj[k]]))
    if (detail && obj.deadline) {
      const line = (obj.description || "").split(/[\n.!?](?=\s)/).find((line) =>
        line.length < 220 && /deadline|apply by|register by|applications? close/i.test(line) &&
        /\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*(?:SGT|HKT|UTC|GMT|Singapore time)\b/i.test(line)
      )
      if (line) output.deadline_time = line.trim()
    }
    return output
  }
  return {
    ...clean(s),
    ...tags(s),
    id: r.item_key,
    batch: r.batch_key,
    day: r.day,
    kind: r.kind,
    position: r.display_pos,
    saved: r.saved,
    tracking: r.tracking,
    rating: r.interested,
    revision: Number(r.revision),
    reason: r.reason,
    mode: r.semantic_mode,
    ranked: r.ranked,
    closed: r.closed,
    updated: r.updated,
    current: r.updated ? clean(r.current_data) : null,
  }
}

export function repository(db, { schema = "opportunity_bot", sync = async (_edit) => {} } = {}) {
  return async (owner, input) => {
    const { op, batch, id, after = 0 } = input
    const result = await db.begin(async (sql) => {
      await sql`SET LOCAL search_path TO ${sql(schema)}`
      const [binding] = await sql`SELECT 1 FROM owner_binding WHERE singleton AND owner_hash=${owner}`
      if (!binding) return null
      const allowed = sql`d.state='sent' AND d.message_id IS NOT NULL AND d.owner_hash=${owner}`
      if (["index", "settings", "saveProfile", "source", "privacy"].includes(op)) {
        return preferences(sql, allowed, input)
      }
      if (op === "change") {
        const [row] = await sql`SELECT v.*,d.kind,d.message_id,d.app_url,d.rating_buttons,d.id AS bid
          FROM deliveries v JOIN digests d ON d.id=v.digest
          WHERE ${allowed} AND d.batch_key=${batch} AND v.item_key=${id} FOR UPDATE OF d,v`
        if (!row) return null
        const { action, revision, request } = input
        if (
          (row.kind === "event" && ["applied", "interview", "offer", "rejected"].includes(action)) ||
          (row.kind === "internship" && ["registered", "attended"].includes(action))
        ) return null
        const [prior] = await sql`SELECT * FROM app_requests WHERE request=${request}`
        if (prior) {
          if (prior.item !== id || Number(prior.expected) !== revision || prior.action !== action) {
            return { conflict: true }
          }
        } else {
          if (Number(row.revision) !== revision) return { conflict: true }
          await sql`INSERT INTO app_requests(request,item,expected,action) VALUES(${request},${id},${revision},${action})`
          if (["yes", "pass", "clear"].includes(action)) {
            const label = action === "clear" ? null : action === "yes"
            const policy = row.provenance?.reason
              ? row.provenance
              : { reason: "organic", version: "organic", rule: false, probability: 1 }
            await sql`INSERT INTO ratings(opportunity,position,policy,interested,changed_at,origin,app_epoch)
              VALUES(${row.opportunity},${row.display_pos},${
              sql.json(policy)
            },${label},clock_timestamp(),'app',1)
              ON CONFLICT(opportunity) DO UPDATE SET interested=excluded.interested,changed_at=excluded.changed_at,origin='app',app_epoch=ratings.app_epoch+1`
          } else if (["save", "unsave"].includes(action)) row.saved = action === "save"
          else row.tracking = action === "reset" ? null : action
          await sql`UPDATE deliveries SET revision=revision+1,saved=${row.saved},tracking=${row.tracking} WHERE item_key=${id}`
        }
        const [state] = await sql`SELECT v.saved,v.tracking,v.revision::int,r.interested AS rating
          FROM deliveries v LEFT JOIN ratings r USING(opportunity) WHERE item_key=${id}`
        if (!prior && row.rating_buttons && ["yes", "pass", "clear"].includes(action)) {
          const buttons =
            await sql`SELECT token AS token_id,position AS ordinal,interested AS verdict,app_epoch AS version,
            opportunity=${row.opportunity} AS selected FROM ratings JOIN deliveries USING(opportunity)
            WHERE digest=${row.bid} ORDER BY position`
          const markup = keyboard(buttons)
          if (row.app_url) {
            markup.inline_keyboard.unshift([{
              text: "View all " + (row.kind === "event" ? "events" : "opportunities"),
              web_app: { url: row.app_url },
            }])
          }
          return { state, edit: { message_id: Number(row.message_id), reply_markup: markup } }
        }
        return { state }
      }
      const detail = op === "detail"
      if (
        batch !== "library" &&
        !(await sql`SELECT 1 FROM digests d WHERE ${allowed} AND d.batch_key=${batch}`).length
      ) return null
      const scope = detail
        ? sql`d.batch_key=${batch} AND v.item_key=${id}`
        : batch === "library"
        ? sql`(v.saved OR v.tracking IS NOT NULL) AND v.item_key>${
          after || "00000000-0000-0000-0000-000000000000"
        }`
        : sql`d.batch_key=${batch} AND v.display_pos>${after}`
      const order = batch === "library" ? sql`v.item_key` : sql`v.display_pos`
      const rows =
        await sql`SELECT v.snapshot,v.item_key,v.display_pos,v.saved,v.tracking,v.revision,r.interested,
          d.day::text,d.kind,d.batch_key,d.semantic_mode,
          coalesce(r.policy->>'reason',v.provenance->>'reason') AS reason,
          coalesce(v.provenance->>'version','') ~ '^[0-9]+$' AS ranked,
          o.data AS current_data,
          (v.snapshot - 'note') IS DISTINCT FROM (o.data - 'note') AS updated,
          EXISTS(SELECT 1 FROM aliases a JOIN programme_checks c ON c.programme=a.key
            WHERE a.opportunity=v.opportunity AND c.state='closed' AND NOT EXISTS(
              SELECT 1 FROM programme_checks n WHERE n.programme=c.programme AND n.state='open' AND n.checked_at>c.checked_at)) AS closed
          FROM deliveries v JOIN digests d ON d.id=v.digest JOIN opportunities o ON o.id=v.opportunity
          LEFT JOIN ratings r ON r.opportunity=v.opportunity
          WHERE ${allowed} AND ${scope} ORDER BY ${order} LIMIT 51`
      if (detail) return rows.length ? card(rows[0], true) : null
      return {
        items: rows.slice(0, 50).map((r) => card(r, false)),
        next: rows.length === 51 ? (batch === "library" ? rows[49].item_key : rows[49].display_pos) : null,
      }
    })
    if (result?.edit) {
      const { edit, state } = result
      if (sync) await sync(edit).catch(() => {})
      return { state }
    }
    return result
  }
}
