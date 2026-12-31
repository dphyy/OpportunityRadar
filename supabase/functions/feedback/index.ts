import postgres from "npm:postgres@3.4.7"
import { handle, recordOwned } from "./handler.mjs"

const bot = Deno.env.get("TELEGRAM_BOT_TOKEN")
const chat = Deno.env.get("TELEGRAM_CHAT_ID")
const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  max: 1,
  prepare: false,
  idle_timeout: 10,
  connect_timeout: 3,
  onnotice: () => {},
})
Deno.serve((request) =>
  handle(request, {
    enabled: Deno.env.get("DELIVERY_ENABLED") === "true" && Boolean(bot),
    secret: Deno.env.get("FEEDBACK_SECRET"),
    chat,
    record: recordOwned(sql, chat),
    telegram: async (method: string, body: object) => {
      const response = await fetch("https://api.telegram.org/bot" + bot + "/" + method, {
        method: "POST",
        redirect: "error",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(3500),
      })
      const result = await response.json()
      if (!result.ok && !result.description?.includes("message is not modified")) {
        throw new Error("Telegram operation failed")
      }
    },
  })
)
