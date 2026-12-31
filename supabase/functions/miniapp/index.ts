import postgres from "npm:postgres@3.4.7"
import { handle, repository } from "./api.mjs"

const env = {
  origin: Deno.env.get("MINI_APP_ORIGIN"),
  token: Deno.env.get("TELEGRAM_BOT_TOKEN"),
  chat: Deno.env.get("TELEGRAM_CHAT_ID"),
}
const db = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  max: 2,
  prepare: false,
  idle_timeout: 10,
  connect_timeout: 4,
  onnotice: () => {},
})
const query = repository(db, {
  sync: async (edit: object) => {
    if (Deno.env.get("DELIVERY_ENABLED") !== "true") return
    const res = await fetch("https://api.telegram.org/bot" + env.token + "/editMessageReplyMarkup", {
      method: "POST",
      redirect: "error",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: env.chat, ...edit }),
      signal: AbortSignal.timeout(3000),
    })
    await res.body?.cancel()
  },
})
Deno.serve((request) => handle(request, env, query))
