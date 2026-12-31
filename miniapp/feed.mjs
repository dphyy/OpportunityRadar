export const states = {
  internship: ["applied", "interview", "offer", "rejected", "withdrawn"],
  event: ["registered", "attended", "withdrawn"],
}
export function target(raw) {
  try {
    if (typeof raw !== "string" || !/^https?:\/\//i.test(raw) || /[\s\\\u0000-\u001f]/.test(raw)) return ""
    const u = new URL(raw)
    if (
      u.username || u.password || u.port || !u.hostname.includes(".") ||
      /\.\d+$|\.(local|localhost|internal|invalid|test|home|lan)\.?$/i.test(u.hostname)
    ) return ""
    return u.href
  } catch {
    return ""
  }
}
let timeZone = "Asia/Singapore"
export function setZone(zone = "Asia/Singapore") {
  new Intl.DateTimeFormat("en", { timeZone: zone })
  timeZone = zone
}
export const today = (instant = new Date()) =>
  new Intl.DateTimeFormat("sv-SE", { timeZone }).format(instant)
export function dateLabel(value, year = false) {
  if (!value) return ""
  const d = new Date(value.slice(0, 10) + "T00:00:00Z")
  return isNaN(d) ? value : d.toLocaleDateString("en-SG", {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    ...(year ? { year: "numeric" } : {}),
  })
}
export function facts(i, day = today()) {
  const current = i.current || i
  const due = current.deadline || i.deadline
  const closed = !!(i.closed || due && due < day || current.date && current.date < day)
  const soon = !!(!closed && due && Date.parse(due) - Date.parse(day) <= 3 * 86400000)
  return { closed, soon, due, url: target(current.url) }
}
export function visible(items, query, filters, sort, day = today()) {
  const terms = query.toLowerCase().trim().split(/\s+/)
  const filtered = items.filter((i) => {
    const { soon, closed, due } = facts(i, day)
    const category = i.category || i.kind
    const label = [category, i.title, i.company, i.location, i.intake, i.date, ...i.topics].join(" ")
      .toLowerCase()
    return terms.every((t) => label.includes(t)) && (!filters.category || category === filters.category) &&
      (!filters.open || (!closed && !!due)) && (!filters.soon || soon) && (!filters.remote || i.remote) &&
      (!filters.part || i.part) && (!filters.saved || i.saved) &&
      (!filters.company || i.company === filters.company) &&
      (!filters.topic || i.topics.includes(filters.topic)) &&
      (!filters.location || i.location === filters.location) &&
      (!filters.intake || i.intake === filters.intake) && (!filters.date || i.date === filters.date) &&
      (!filters.status || (i.tracking || "none") === filters.status) &&
      (!filters.rating ||
        (i.rating == null ? "unrated" : i.rating ? "interested" : "pass") === filters.rating)
  })
  return filtered.sort((a, b) => {
    const A = facts(a, day), B = facts(b, day)
    const latest = b.day.localeCompare(a.day)
    const deadline = (A.due || "9999").localeCompare(B.due || "9999")
    if (sort === "newest") return latest || a.position - b.position
    return Number(A.closed) - Number(B.closed) || Number(B.soon) - Number(A.soon) ||
      (sort === "deadline" || A.soon ? deadline : 0) || latest || a.position - b.position
  })
}
export async function pages(fetchPage, batch, expected) {
  const seen = new Set(), rows = []
  let after = 0
  do {
    const page = await fetchPage({ op: "page", batch, after })
    for (const item of page.items) {
      if (seen.has(item.id) || batch !== "library" && item.batch !== batch) throw Error("Invalid batch")
      seen.add(item.id)
      rows.push(item)
    }
    if (page.next !== null && page.next <= after) throw Error("Invalid cursor")
    after = page.next
  } while (after != null)
  if (expected != null && rows.length !== expected) throw Error("Incomplete batch")
  return rows
}
