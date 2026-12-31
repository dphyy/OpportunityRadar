import { mkdir, readFile, writeFile } from "node:fs/promises"
import { fileURLToPath } from "node:url"
const url = new URL(process.env.MINI_API_URL || "https://example.invalid/functions/v1/miniapp")
if (
  url.protocol !== "https:" || url.username || url.password || url.search || url.hash ||
  url.pathname !== "/functions/v1/miniapp"
) throw Error("Expected HTTPS Mini App endpoint")
const dir = fileURLToPath(new URL("./", import.meta.url))
await mkdir(dir + "dist", { recursive: true })
for (const name of ["index.html", "styles.css", "app.mjs", "feed.mjs", "settings.mjs"]) {
  const content = await readFile(dir + name, "utf8")
  await writeFile(
    dir + "dist/" + name,
    content.replace("https://example.invalid/functions/v1/miniapp", url.href),
  )
}
await writeFile(
  dir + "dist/_headers",
  `/*
  Cache-Control: no-store
  Referrer-Policy: no-referrer
  X-Content-Type-Options: nosniff
  Permissions-Policy: camera=(), microphone=(), geolocation=()
  Content-Security-Policy: default-src 'none'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; connect-src ${url.origin}; base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org
`,
)
if (url.hostname === "example.invalid") console.log("Local check only. Set MINI_API_URL for deployment.")
