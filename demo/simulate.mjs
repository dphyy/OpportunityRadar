// Loaded only by the loopback demo server. All state is private to this browser tab.
import { packs, profileError } from "./profile.mjs"
import { setZone, states, today } from "./feed.mjs"
let profile = new URLSearchParams(location.search).has("setup") ? null : {
  version: 2,
  frequency: "off",
  categories: ["internship", "job", "event", "hackathon"],
  full_time_jobs_only: true,
  experience: "early",
  countries: ["Singapore"],
  cities: [],
  source_packs: ["singapore"],
  custom_sources: [],
  ai_mode: "smart",
  timezone: "Asia/Singapore",
  interests: ["Design", "Engineering", "Marketing"],
}
let revision = 0
setZone("Asia/Singapore")
const stamp = (n) => today(new Date(Date.now() + 86400000 * n))
const batches = [], rows = []
function add(kind, offset, list) {
  // A first-time setup has no delivery history, even after saving a profile.
  if (!profile) return
  const batch = { batch: crypto.randomUUID(), kind, day: stamp(offset), total: list.length }
  batches.push(batch)
  list.forEach(([title, company, location, topic, description, category = kind], i) => {
    const id = crypto.randomUUID()
    const url = "https://example.org/" + id
    rows.push({
      ...batch,
      id,
      category,
      url,
      source: url,
      title,
      company,
      location,
      topics: [topic],
      description,
      intake: kind === "event" ? "" : "Flexible start",
      date: kind === "event" ? stamp(12 + i) : "",
      deadline: stamp(2 + 4 * i),
      position: i + 1,
      part: location.includes("Part-time"),
      remote: /Remote|Hybrid/.test(location),
      mode: "hybrid",
      reason: "baseline",
      rating: null,
      saved: false,
      tracking: null,
      revision: 0,
    })
  })
}
add("internship", 0, [
  [
    "Product Design Intern",
    "Cloudberry Studio",
    "Singapore · Hybrid",
    "Design",
    "Prototype a ticketing app, interview users and test accessible navigation.",
  ],
  [
    "Graduate Mechanical Engineer",
    "Harbor Workshop",
    "Singapore · Full-time",
    "Engineering",
    "Design a bike rack, select materials and document assembly trials.",
    "job",
  ],
  [
    "Brand Marketing Intern",
    "Willow Press",
    "Singapore · Remote · Part-time",
    "Marketing",
    "Plan a summer reading campaign with independent bookshops.",
  ],
])
add("event", 0, [
  [
    "Design Portfolio Clinic",
    "Cloudberry Studio",
    "Singapore",
    "Design",
    "Bring a portfolio project for a small group critique.",
  ],
  [
    "Textiles Hackathon",
    "North Loom",
    "Singapore",
    "Engineering",
    "Explore new ways to reuse scraps with local design students.",
    "hackathon",
  ],
])
add("internship", -1, [
  [
    "Communications Intern",
    "Harbor Workshop",
    "Singapore · Part-time",
    "Marketing",
    "Draft a newsletter and create short workshop guides.",
  ],
])

function simulate({ op, batch, id, action, ...input }) {
  const progress = Object.keys(states).map((kind) => ({
    kind,
    stage: "baseline",
    labels: rows.filter((r) => r.kind === kind && r.rating != null).length,
  }))
  const flags = {
    editable: true,
    onboarded: !!profile,
    timezone: profile?.timezone || "Asia/Singapore",
    mode: profile?.ai_mode || "basic",
    progress,
  }
  switch (op) {
    case "index":
      return { batches, ...flags }
    case "page":
      return {
        items: rows.filter((r) => batch === "library" ? r.saved || r.tracking : r.batch === batch),
        next: null,
      }
    case "detail":
      return rows.find((r) => r.id === id)
    case "change": {
      const row = rows.find((r) => r.id === id)
      if (action === "save" || action === "unsave") row.saved = action === "save"
      else if (["yes", "pass", "clear"].includes(action)) {
        row.rating = action === "clear" ? null : action === "yes"
      } else row.tracking = action === "reset" ? null : action
      row.revision++
      return { state: row }
    }
    case "settings":
      return { profile, revision, packs, sources: [], candidates: [], history: [], ...flags }
    case "saveProfile": {
      const error = profileError(input.profile)
      if (error) return { error }
      profile = input.profile
      return { revision: ++revision }
    }
    case "privacy": {
      if (action === "export") return { profile, items: rows }
      if (action === "reset") rows.forEach((r) => r.rating = null)
      if (action === "delete") {
        rows.length = 0
        batches.length = 0
        profile = null
      }
      return { ok: true }
    }
    default:
      return { error: "This action is unavailable in the synthetic demo." }
  }
}
const back = document.querySelector("#back")
window.Telegram = {
  WebApp: {
    initData: "simulated",
    ready() {},
    expand() {},
    onEvent() {},
    isVersionAtLeast: () => true,
    BackButton: {
      show() {
        back.hidden = false
      },
      hide() {
        back.hidden = true
      },
      onClick(f) {
        back.onclick = f
      },
    },
    openLink() {
      alert("This listing is fictional. Use the title to open its details and try tracking an application.")
    },
  },
}
// No network fallback. CSP also blocks browser connections outside this fixture.
window.fetch = async (url, opts) => {
  if (url !== "https://example.invalid/functions/v1/miniapp") throw Error("Demo request blocked")
  const result = simulate(JSON.parse(opts.body))
  return Response.json(result, { status: result.error ? 400 : 200 })
}
await import("./app.mjs")
