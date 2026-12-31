import { packs, profileError } from "./profile.mjs"

export function settingsError(input) {
  const { op, action } = input
  if (op === "saveProfile") {
    if (!Number.isSafeInteger(input.revision) || input.revision < 0) return "Reload your profile."
    return profileError(input.profile)
  }
  if (op === "source") {
    if (
      !["dismiss", "enable", "disable", "retry"].includes(action) || typeof input.url !== "string" ||
      !input.url || input.url.length > 2000
    ) {
      return "Choose a source and a valid action."
    }
  }
  if (op === "privacy") {
    if (action === "export") return null
    if (!["delete", "reset"].includes(action) || input.confirm !== action.toUpperCase()) {
      return "Confirmation required."
    }
  }
  return null
}

async function controls(sql) {
  const sources =
    await sql`SELECT url,status,detail,publisher,purpose,cadence,checked_at,success_at,disabled,discovered_from
    FROM sources WHERE cadence <> 'retired' ORDER BY publisher,url`
  const candidates = await sql`SELECT url,parent,label FROM source_suggestions
    WHERE result='awaiting approval' ORDER BY created_at DESC, url`
  const history = await sql`SELECT kind,week::text,stage,decision FROM learning_runs ORDER BY week DESC,kind`
  return { sources, candidates, history }
}

export async function preferences(sql, allowed, input) {
  const { op, action, profile, url } = input
  const error = settingsError(input)
  if (error) return { error }
  const changing = op === "saveProfile" || op === "source" || (op === "privacy" && action !== "export")
  if (changing) {
    // Avoid mixing an old collection snapshot with changed settings.
    const [lock] = await sql`SELECT pg_try_advisory_xact_lock(hashtext('sg-opportunity-bot')) AS acquired`
    if (!lock.acquired) {
      return { conflict: true, error: "Collection or training is in progress. Try again shortly." }
    }
  }
  const [state] = await sql`SELECT zone AS timezone,editable,mode FROM runtime_settings WHERE singleton`
  if (!state) return null
  const [record] = state.editable
    ? await sql`SELECT settings,revision FROM owner_profile WHERE singleton`
    : []
  const revision = record?.revision ?? 0
  if (op === "saveProfile") {
    if (!state.editable) return null
    if (revision !== input.revision) return { conflict: true }
    if (
      profile.frequency !== "off" && !["daily", "weekly"].includes(record?.settings?.frequency) &&
      input.activate !== true
    ) {
      return { error: "Explicitly activate delivery to resume notifications." }
    }
    const zone = profile.timezone ?? "Asia/Singapore"
    if (!(await sql`SELECT 1 FROM pg_timezone_names WHERE name=${zone}`).length) {
      return { error: "Select an IANA timezone." }
    }
    // A direct Supabase edit may not take the collector lock. Check the revision in the
    // write itself, and never recreate a deleted profile from an already-open form.
    const [updated] = record
      ? await sql`UPDATE owner_profile SET settings=${sql.json(profile)}
          WHERE singleton AND revision=${input.revision} RETURNING revision`
      : await sql`INSERT INTO owner_profile(singleton,settings) VALUES(true,${sql.json(profile)})
          ON CONFLICT(singleton) DO NOTHING RETURNING revision`
    if (!updated) return { conflict: true }
    await sql`UPDATE runtime_settings SET zone=${zone},mode=${profile.ai_mode || "basic"} WHERE singleton`
    return { revision: updated.revision }
  }
  if (op === "source") {
    if (!state.editable) return null
    if (action === "dismiss") {
      const result = await sql`UPDATE source_suggestions SET result='dismissed',checked_at=now()
        WHERE url=${url} AND result='awaiting approval' RETURNING url`
      return result.length ? { ok: true } : null
    }
    const assignment = action === "retry"
      ? sql`checked_at=NULL,retry_at=NULL`
      : sql`disabled=${action === "disable"}`
    const result =
      await sql`UPDATE sources SET ${assignment} WHERE url=${url} AND cadence <> 'retired' RETURNING url`
    return result.length ? { ok: true } : null
  }
  if (op === "privacy") {
    if (action === "export") {
      const items =
        await sql`SELECT d.day::text,d.kind,v.snapshot AS listing,v.saved,v.tracking,r.interested AS rating,r.changed_at AS rated_at
        FROM deliveries v JOIN digests d ON v.digest=d.id LEFT JOIN ratings r USING(opportunity)
        WHERE ${allowed} ORDER BY d.day DESC,d.kind,v.display_pos`
      return {
        exportedAt: new Date().toISOString(),
        profile: record?.settings ?? null,
        items,
        ...await controls(sql),
      }
    }
    await sql`SELECT purge_owner_data(${action === "delete"})`
    return { ok: true }
  }
  const progress = await sql`SELECT d.kind,count(r.interested)::int AS labels,
    (SELECT report->>'rank_min' FROM learning_runs WHERE kind=d.kind ORDER BY week DESC LIMIT 1) AS rank_min,
    coalesce((SELECT m.stage FROM learning_state a JOIN learning_models m ON m.id=a.active
       WHERE a.kind=d.kind AND NOT a.paused),'baseline') AS stage,
    (SELECT max(week)::text FROM learning_runs WHERE kind=d.kind) AS evaluated
    FROM digests d JOIN deliveries v ON v.digest=d.id LEFT JOIN ratings r USING(opportunity)
    WHERE ${allowed} GROUP BY d.kind`
  const flags = { ...state, onboarded: !state.editable || !!record, progress }
  if (op === "settings") {
    return { ...flags, profile: record?.settings ?? {}, revision, packs, ...await controls(sql) }
  }
  const batches = await sql`SELECT d.batch_key AS batch,d.day::text,d.kind,count(*)::int AS total
    FROM digests d JOIN deliveries v ON d.id=v.digest WHERE ${allowed}
    GROUP BY d.id ORDER BY d.day DESC,d.kind DESC`
  return { ...flags, batches }
}
