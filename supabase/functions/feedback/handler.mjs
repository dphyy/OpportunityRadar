// The only externally reachable operation is a Telegram callback. No request,
// database error or Telegram response body is written to logs.
export function keyboard(rows) {
  const index = rows.findIndex((row) => row.selected)
  const current = rows[index]
  const button = (text, action, row = current) => ({
    text,
    callback_data: action + "." + row.token_id + (row.version ? "." + row.version : ""),
  })
  const nav = []
  if (index > 0) nav.push(button("‹ Previous", "p", rows[index - 1]))
  nav.push(button("Item " + current.ordinal + " of " + rows.length, "p"))
  if (index + 1 < rows.length) nav.push(button("Next ›", "p", rows[index + 1]))
  return {
    inline_keyboard: [nav, [
      button((current.verdict === true ? "✓ " : "") + "Interested", "y"),
      button((current.verdict === false ? "✓ " : "") + "Not interested", "n"),
      button("Clear", "c"),
    ]],
  }
}

function authorised(header, expected) {
  if (!expected || expected.length < 32 || header?.length !== expected.length) return false
  let difference = 0
  for (let i = 0; i < header.length; i++) difference |= header.charCodeAt(i) ^ expected.charCodeAt(i)
  return difference === 0
}

// Authorise and mutate under the same digest lock. Never infer ownership
// from Telegram message numbers, which can repeat in a different chat.
export function recordOwned(db, chat, schema = "opportunity_bot") {
  return async (mid, token, seq, action, epoch = 0) => {
    const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(chat))
    const owner = Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, "0")).join("")
    return await db.begin(async sql => {
      await sql`SET LOCAL search_path TO ${sql(schema)}`
      const [row] = await sql`SELECT d.app_url FROM ratings r
        JOIN deliveries v ON v.opportunity=r.opportunity
        JOIN digests d ON d.id=v.digest
        JOIN owner_binding b ON b.singleton AND b.owner_hash=d.owner_hash
        WHERE b.owner_hash=${owner} AND d.message_id=${mid} AND d.state='sent'
          AND d.rating_buttons AND r.token=${token} FOR UPDATE OF d`
      if (!row) return []
      return await sql`SELECT *, ${row.app_url}::text AS app_url
        FROM record_choice(${mid},${token},${seq},${action},${epoch})`
    })
  }
}

export async function handle(request, { secret, chat, record, telegram, enabled }) {
  if (
    request.method !== "POST" || !authorised(request.headers.get("x-telegram-bot-api-secret-token"), secret)
  ) {
    return new Response(null, { status: 403 })
  }
  // Acknowledge an authenticated update while paused, without recording
  // a private rating or requesting a retry that could be delivered later.
  if (enabled !== true) return new Response(null, { status: 200 })
  try {
    const update = await request.json()
    const q = update.callback_query
    const message = q?.message
    const parsed = /^([yncp])\.([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})(?:\.(\d{1,9}))?$/.exec(q?.data)
    if (
      !parsed || !Number.isSafeInteger(update.update_id) || !q.id ||
      !Number.isSafeInteger(message?.message_id) || !Number.isSafeInteger(q.from?.id) ||
      !Number.isSafeInteger(message.chat?.id) || !/^[1-9]\d*$/.test(chat) ||
      message.chat?.type !== "private" || String(message.chat.id) !== chat ||
      q.from?.is_bot !== false || String(q.from.id) !== chat
    ) {
      return new Response(null, { status: 200 })
    }
    const rows = await record(
      message.message_id,
      parsed[2],
      update.update_id,
      parsed[1],
      ...(parsed[3] ? [Number(parsed[3])] : []),
    )
    if (!rows.length) return new Response(null, { status: 200 })
    // Expired callbacks can no longer be acknowledged, but the edit can still succeed.
    const markup = keyboard(rows)
    const url = rows[0].app_url
    if (url?.startsWith("https://")) {
      markup.inline_keyboard.unshift([{ text: "Open digest", web_app: { url } }])
    }
    await Promise.all([
      telegram("answerCallbackQuery", { callback_query_id: q.id }).catch(() => {}),
      telegram("editMessageReplyMarkup", {
        chat_id: chat,
        message_id: message.message_id,
        reply_markup: markup,
      }),
    ])
    return new Response(null, { status: 200 })
  } catch {
    return new Response(null, { status: 503 })
  }
}
