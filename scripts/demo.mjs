// Serve an isolated, offline copy of the Mini App from the working tree.
import { createServer } from "node:http"
import { once } from "node:events"
import { readFile } from "node:fs/promises"
import { pathToFileURL } from "node:url"

export async function startDemo(port = 0) {
  const assets = new Map()
  const read = (file) => readFile(new URL("../" + file, import.meta.url), "utf8")
  for (const file of ["styles.css", "app.mjs", "settings.mjs", "feed.mjs"]) {
    assets.set("/" + file, await read("miniapp/" + file))
  }
  assets.set("/simulate.mjs", await read("demo/simulate.mjs"))
  assets.set("/demo.css", await read("demo/demo.css"))
  assets.set("/profile.mjs", await read("supabase/functions/miniapp/profile.mjs"))
  const page = (await read("miniapp/index.html"))
    .replace(
      /<script src="https:\/\/telegram\.org\/[^"]+"><\/script>/,
      '<link rel="stylesheet" href="/demo.css">',
    )
    .replace("<title>", "<title>Synthetic demo · ")
    .replace(
      "<body>",
      `<body><aside>
      <button id="back" hidden>‹ Back</button>
      <span><b>Synthetic demo</b> · Resets on reload</span>
      <a href="/?setup">Setup</a><a href="/">Restart</a>
    </aside>`,
    )
    .replace('src="./app.mjs"', 'src="/simulate.mjs"')
  if (page.includes("telegram.org") || !page.includes('src="/simulate.mjs"')) {
    throw Error("Mini App markup changed. Check the offline demo entry point.")
  }
  assets.set("/", page)
  const server = createServer((req, res) => {
    const path = req.url.split("?")[0]
    if (
      req.method !== "GET" || !assets.has(path) ||
      req.headers.host !== server.address().address + ":" + server.address().port
    ) {
      return res.writeHead(404).end()
    }
    res.writeHead(200, {
      "Cache-Control": "no-store",
      "Content-Type":
        (path === "/" ? "text/html" : path.endsWith(".css") ? "text/css" : "text/javascript") +
        "; charset=utf-8",
      "Content-Security-Policy":
        "default-src 'none'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
      "Referrer-Policy": "no-referrer",
      "X-Content-Type-Options": "nosniff",
    })
    res.end(assets.get(path))
  })
  server.listen(port, "127.0.0.1")
  await once(server, "listening")
  return { server, url: "http://127.0.0.1:" + server.address().port }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const { url } = await startDemo(Number(process.argv[2] ?? 0))
  console.log("Synthetic OpportunityRadar demo at " + url + "/  •  Ctrl+C to stop")
}
