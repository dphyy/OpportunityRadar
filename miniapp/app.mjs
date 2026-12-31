import { learningSummary, settingsView } from "./settings.mjs"
import { dateLabel, facts, pages, setZone, states, target, today, visible } from "./feed.mjs"
const tg = window.Telegram?.WebApp
const endpoint = "https://example.invalid/functions/v1/miniapp"
const $ = (s) => document.querySelector(s)
const app = $("#app"), nav = $("#nav"), sheet = $("#sheet")
let date = today()
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]),
  )
const names = {
  internship: "Careers",
  event: "Events",
  feed: "Feed",
  saved: "Saved",
  tracker: "Tracker",
  history: "History",
  settings: "Settings",
}
const paths = {
  logo: "M3 11 21 3l-7 18-3-8-8-2Zm8 2L21 3",
  feed: "M4 5h16v14H4zM4 10h16M10 10v9",
  saved: "M6 4Q6 3 7 3H17Q18 3 18 4V21L12 17 6 21Z",
  tracker: "M4 19V12M12 19V5M20 19V9",
  history: "M3 5v5h5M3 10a9 9 0 1 1 1 7M12 7v5l4 2",
  settings: "M2 7h6m4 0h10M2 17h10m4 0h6M8 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M12 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
  person: "M4 21a8 8 0 0 1 16 0M8 7a4 4 0 1 1 8 0 4 4 0 1 1-8 0",
  interests: "M12 21 3.5 12a6 6 0 0 1 8.5-8 6 6 0 0 1 8.5 8Z",
  compass: "M2 12a10 10 0 1 1 20 0 10 10 0 1 1-20 0M8 16l2-6 6-2-2 6Z",
  lock: "M5 10h14v11H5ZM8 10V7a4 4 0 0 1 8 0v3M12 14v3",
  ring: "M4 17h16l-2-3V9a6 6 0 0 0-12 0v5zM10 20a2 2 0 0 0 4 0",
  back: "m15 5-7 7 7 7",
  search: "M17 17l4 4M10.5 3a7.5 7.5 0 1 1 0 15a7.5 7.5 0 0 1 0-15",
  filters: "M3 7h4m4 0h10M3 17h10m4 0h4M7 5v4h4V5zM13 15v4h4v-4z",
  time: "M12 3a9 9 0 1 1 0 18a9 9 0 0 1 0-18M12 7v5l3 2",
  pin: "M12 21S5 14 5 9a7 7 0 0 1 14 0c0 5-7 12-7 12Zm0-14a2 2 0 1 1 0 4a2 2 0 0 1 0-4",
  calendar: "M4 5h16v15H4zM4 10h16M8 3v4m8-4v4",
  arrow: "M6 18 18 6M7 6h11v11",
  next: "m9 5 7 7-7 7",
  close: "M6 6l12 12M18 6 6 18",
  yes: "M4 12l5 5L20 6",
  pass: "M5 12h14M12 3a9 9 0 1 1 0 18a9 9 0 0 1 0-18",
  sparkle: "M10 3l2.4 6.6L19 12l-6.6 2.4L10 21l-2.4-6.6L1 12l6.6-2.4ZM19 2v6M16 5h6",
}
const icon = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`
const btn = (act, body, cls = "", atts = "") =>
  `<button type="button" data-act="${act}" class="${cls}" ${atts}>${body}</button>`
const aria = (text, on) => `aria-label="${esc(text)}" ${on === undefined ? "" : `aria-pressed="${!!on}"`}`
const badge = (label, cls = "blue") => `<span class="flag ${cls}">${esc(label)}</span>`
const cap = (t) => t[0].toUpperCase() + t.slice(1)
let route = "feed", kind = "internship", day = date, meta = [], progress = [], pool = [], active = null
let busy = false, failure = "", generation = 0, dialogEpoch = 0, slots = 20, info = null, toastTimer
let q = "", filters = {}, sort = "recommended", editable = false, onboarded = false
const pending = new Map(), views = new Map()
const scope = () => route === "feed" ? route + ":" + kind + ":" + day : route
const item = (id) => pool.find((i) => i.id === id)
const count = (d, k) => meta.find((b) => b.day === d && b.kind === k)?.total || 0
const hasFilters = () => q.trim() || Object.values(filters).some(Boolean)
const notify = (text) => {
  clearTimeout(toastTimer)
  if (sheet.open) $("#toast").textContent = ""
  const target = sheet.open ? $("#sheet-status") : $("#toast")
  if (!target) return
  target.textContent = text
  toastTimer = setTimeout(() => target.textContent = "", 3200)
}
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
async function api(body) {
  if (!tg?.initData) {
    const error = Error("401")
    clearSession(error)
    throw error
  }
  const mark = generation
  const res = await fetch(endpoint, {
    method: "POST",
    cache: "no-store",
    redirect: "error",
    credentials: "omit",
    referrerPolicy: "no-referrer",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, init: tg.initData }),
    signal: AbortSignal.timeout(13000),
  })
  if (!res.ok) {
    const error = Error(String(res.status))
    if (
      mark === generation &&
      (res.status === 401 || res.status === 403 || res.status === 404 && body.op === "index")
    ) {
      clearSession(error)
    }
    if (res.status === 400) error.detail = (await res.json().catch(() => ({}))).error
    throw error
  }
  return res.json()
}
function description(err) {
  return ({
    "401": "Open this digest again from your private Telegram chat to continue.",
    "403": "This app is not available from this address.",
    "404": "This digest or item is unavailable. Try Today or History.",
    "409": "Updated elsewhere. The latest version has been loaded.",
  })[err.message] ||
    (navigator.onLine
      ? "Could not load the latest changes. Please retry."
      : "You’re offline. Reconnect and try again.")
}
function remember() {
  views.set(scope(), { q, filters: { ...filters }, sort, slots, y: scrollY })
}
function restore() {
  const s = views.get(scope()) || {}
  q = s.q || ""
  filters = s.filters || {}
  sort = s.sort || "recommended"
  slots = s.slots || 20
  return s.y || 0
}
let settings
function clearSession(error) {
  generation++
  settings?.destroy()
  settings = null
  closeSheet()
  views.clear()
  restore()
  pool = []
  meta = []
  progress = []
  editable = onboarded = busy = false
  failure = description(error)
  $("#toast").textContent = ""
  nav.hidden = false
  draw()
}
async function openView(change = {}, restoreView = true) {
  if (settings?.busy) return notify("Finishing your changes…")
  settings?.destroy()
  settings = null
  nav.hidden = false
  date = today()
  const mark = ++generation
  if (restoreView) remember()
  if (sheet.open) closeSheet()
  route = change.route || route
  kind = change.kind || kind
  day = change.day || day
  const y = restoreView ? restore() : 0
  failure = ""
  busy = true
  pool = []
  draw()
  try {
    const idx = await api({ op: "index" })
    if (mark !== generation) return
    setZone(idx.timezone)
    if (day === date && !change.day) day = today()
    date = today()
    meta = idx.batches
    progress = idx.progress
    editable = idx.editable
    onboarded = idx.onboarded
    if (change.launch && idx.editable && !idx.onboarded) route = "settings"
    if (route === "settings") {
      const data = await api({ op: "settings" })
      if (mark !== generation) return
      settings = settingsView({
        data,
        api,
        icon,
        esc,
        btn,
        notify,
        nav,
        description,
        onboarding: change.launch && data.editable && !data.onboarded,
        refresh: (home = false) => {
          views.clear()
          go({ route: home ? "feed" : "settings", day: today() })
        },
      })
      return
    }
    if (change.launch) {
      const key = new URLSearchParams(location.search).get("batch")
      const exact = key ? meta.find((b) => b.batch === key) : meta[0]
      if (key && !exact) throw Error("404")
      if (exact) {
        kind = exact.kind
        day = exact.day
      }
    }
    const list = await loadView(idx.batches)
    if (mark === generation) pool = list
  } catch (error) {
    if (mark !== generation) return
    failure = description(error)
  } finally {
    if (mark === generation) {
      busy = false
      draw()
      scrollTo(0, y)
    }
  }
}
function loadView(batches) {
  const mark = generation
  const read = (body) => {
    if (generation !== mark) throw Error("Stale view")
    return api(body)
  }
  if (route === "saved" || route === "tracker") return pages(read, "library")
  const current = batches.find((b) => b.day === day && b.kind === kind)
  return route === "feed" && current ? pages(read, current.batch, current.total) : []
}
const listed = () => route === "feed" ? pool : pool.filter((i) => route === "saved" ? i.saved : i.tracking)
function empty(title, message, action = "") {
  return `<section class="empty"><div class="bigicon">${icon(route)}</div><h2>${esc(title)}</h2><p>${
    esc(message)
  }</p>${action}</section>`
}
function noDigest() {
  if (!meta.length) {
    return empty(
      "No digests yet",
      editable
        ? "Digests appear here after delivery to Telegram. Saving a profile alone won’t send alerts. Check Notifications and make sure your bot is set up to send."
        : "Digests appear here after delivery to Telegram. Check your bot’s delivery settings and schedule.",
      editable ? btn("settings", "Review settings", "primary") : "",
    )
  }
  const other = kind === "event" ? "internship" : "event"
  const title = kind === "event" ? "No events delivered" : "No career listings delivered"
  const description = kind === "event" ? "events or hackathons" : "internships, jobs or scholarships"
  return empty(
    title,
    `No digest for ${description} was sent on ${dateLabel(day, true)}.`,
    count(day, other)
      ? btn(other, `View ${names[other]} (${count(day, other)})`, "primary")
      : btn("history", "Browse history", "primary"),
  )
}
function draw() {
  const feed = route === "feed"
  const old = day !== date
  const title = feed ? (old ? dateLabel(day, true) : "Today") : names[route]
  nav.innerHTML = Object.keys(paths).filter((n) =>
    ["feed", "saved", "tracker", "history", "settings"].includes(n)
  ).map(
    (n) => btn(n, icon(n) + names[n], "", route === n ? 'aria-current="page"' : ""),
  ).join("")
  const jump = old && feed ? btn("today", "Today", "link") : ""
  app.setAttribute("aria-busy", String(busy))
  app.innerHTML = `<header class="split"><div class="brand"><span class="logo">${
    icon("logo")
  }</span>OpportunityRadar</div>
 <div class="row">${jump}${
    btn("progress", icon("sparkle"), "pale icon", aria("Learning progress"))
  }</div></header>
 <div class="heading split"><div><div class="kicker">${
    feed ? (old ? "Previous digest" : dateLabel(date, true)) : "Your library"
  }</div><h1>${esc(title)}</h1></div>
 ${feed && !old ? btn("history", icon("calendar"), "blue icon", aria("Browse by date")) : ""}</div>
 ${
    feed
      ? `<div class="tabs">${
        ["internship", "event"].map((k) =>
          btn(k, `${names[k]} <span class="count">${count(day, k)}</span>`, "", aria(names[k], k === kind))
        ).join("")
      }</div>`
      : ""
  }
 <div id="body"></div>`
  const body = $("#body")
  if (failure) {
    body.innerHTML = empty(
      "Unable to open",
      failure,
      btn("retry", "Try again", "primary") + btn("today", "Today", "link"),
    )
    return
  }
  if (busy) {
    body.innerHTML =
      '<div class="grid" aria-label="Loading"><div class="loading"></div><div class="loading"></div></div>'
    return
  }
  if (route === "settings") {
    app.querySelector(".heading").remove()
    app.querySelector("header .row").remove()
    settings.mount(body)
    return
  }
  if (route === "history") {
    body.innerHTML = meta.length
      ? Array.from(new Set(meta.map((b) => b.day))).map((d) =>
        `<section class="plate"><h3>${d === date ? "Today · " : ""}${dateLabel(d, true)}</h3>${
          meta.filter((b) => b.day === d).map((b) =>
            btn(
              "batch",
              `<span>${names[b.kind]} · ${b.total}</span>${icon("next")}`,
              "split link wide",
              `data-key="${b.batch}"`,
            )
          ).join("")
        }</section>`
      ).join("")
      : noDigest()
    return
  }
  if (!pool.length && feed) {
    body.innerHTML = noDigest()
    return
  }
  body.innerHTML = `<div class="controls"><div class="box">${
    icon("search")
  }<input type="search" id="search" aria-label="Search ${
    feed ? "this digest" : names[route]
  }" placeholder="Search by title, topic or type" value="${esc(q)}"></div>${
    btn("filters", icon("filters"), "filter", aria("All filters"))
  }</div>
 <div id="chips" class="chips"></div><div id="results"></div>`
  $("#search").oninput = (e) => {
    q = e.target.value
    slots = 20
    results()
  }
  results()
}
const filterNames = {
  category: "Opportunity type",
  soon: "Closing soon",
  open: "Open deadline",
  remote: "Remote or hybrid",
  part: "Part-time",
  saved: "Saved",
  rating: "Rating",
  intake: "Intake",
  company: "Organisation",
  topic: "Topic",
  date: "Event date",
  location: "Location",
  status: "Tracking status",
}
function results() {
  if (!$("#results")) return
  const all = listed()
  const quick = ["soon"]
  if (all.some((i) => i.remote)) quick.push("remote")
  if (all.some((i) => i.part)) quick.push("part")
  $("#chips").innerHTML = Array.from(new Set([...quick, ...Object.keys(filters).filter((k) => filters[k])]))
    .map((k) =>
      btn(
        "chip",
        (k === "soon" ? icon("time") : k === "saved" ? icon("saved") : "") +
          esc(typeof filters[k] === "string" ? cap(filters[k]) : filterNames[k]) +
          (filters[k] ? icon("close") : ""),
        "chip",
        aria(
          typeof filters[k] === "string" ? `Clear ${filterNames[k]} ${filters[k]}` : filterNames[k],
          !!filters[k],
        ) + ` data-filter="${k}"`,
      )
    ).join("")
  const rows = visible(all, q, filters, sort)
  const due = rows.filter((i) => i.saved && !i.tracking && facts(i).soon)
  const label = route === "feed" ? "in this digest" : route === "tracker" ? "tracked" : "saved"
  const clear = rows.length && hasFilters() ? btn("clear", "Clear all", "link") : ""
  const noItems = hasFilters()
    ? empty(
      "No matches",
      route === "feed"
        ? "Search only covers this digest. Try a different word or look in History for another date."
        : route === "saved"
        ? "Search only covers your bookmarks. Try a different word or remove a filter."
        : "Search only covers listings you track. Try a different word or remove a filter.",
      btn("clear", "Clear all", "blue"),
    )
    : route === "saved"
    ? empty(
      "Nothing saved yet",
      "Tap the bookmark on a listing to keep it here. Interested and Pass only record your rating.",
      btn("feed", "Explore feed", "primary"),
    )
    : empty(
      "Your tracker is empty",
      "Tap a title and choose your application or event status. Update it here as things change.",
      btn("feed", "Explore feed", "primary"),
    )
  $("#results").innerHTML = `${
    due.length && route === "saved"
      ? btn("due", icon("time") + due.length + " saved closing soon", "plate reminder")
      : ""
  }
 <div class="bar"><span aria-live="polite">${rows.length} ${
    hasFilters() ? "of " + all.length : label
  }</span>${clear}<select id="sort" aria-label="Sort">${
    options(["recommended", "deadline", "newest"], sort)
  }</select></div>
 ${rows.length ? `<div class="grid">${rows.slice(0, slots).map(card).join("")}</div>` : noItems}
 ${slots < rows.length ? btn("more", `Show more · ${rows.length - slots} remaining`, "pale more") : ""}`
}
function flags(i) {
  const { closed, soon, due } = facts(i)
  return `<div class="flags">${
    closed
      ? badge("Closed", "due")
      : due
      ? badge((i.kind === "event" ? "Register by " : "Apply by ") + dateLabel(due), soon ? "due" : "blue")
      : ""
  }${i.paid ? badge("Paid event", "due") : ""}${i.updated ? badge("Updated", "t2") : ""}${
    i.tracking ? badge(cap(i.tracking), "t1") : ""
  }${!i.tracking && i.saved ? badge("Saved", "blue") : ""}${
    badge(cap(i.category || i.kind) + (route === "feed" ? "" : " · " + dateLabel(i.day)), "t2")
  }</div>`
}
function metaLine(i) {
  const when = i.intake || dateLabel(i.date, true) ||
    (i.kind === "event" ? "Date unspecified" : "Intake unspecified")
  return `<div class="meta">${when ? `<span>${icon("calendar")}${esc(when)}</span>` : ""}${
    i.location ? `<span>${icon("pin")}${esc(i.location)}</span>` : ""
  }</div>`
}
function saveButton(i) {
  return btn("save", icon("saved"), "icon mark", aria(i.saved ? "Unsave" : "Save", i.saved))
}
function actions(i) {
  const f = facts(i)
  return `<div class="actions">${
    btn("yes", icon("yes") + "Interested", "", aria("Interested", i.rating === true))
  }${btn("pass", icon("pass") + "Pass", "", aria("Pass", i.rating === false))}
 ${
    btn(
      "visit",
      f.closed
        ? "Closed"
        : !f.url
        ? "No link"
        : (i.kind === "event" ? "Register" : "Apply") + icon("arrow"),
      "primary",
      f.closed || !f.url ? "disabled" : "",
    )
  }</div>`
}
function card(i) {
  const initial = (i.company || "?").split(/\s+/).slice(0, 2).map((t) => Array.from(t)[0]).join("")
    .toUpperCase()
  return `<article class="card" data-id="${i.id}"><div class="split"><div class="row"><span class="mono t${
    (initial.codePointAt(0) || 0) % 4
  }">${esc(initial)}</span><span class="org">${esc(i.company)}</span></div>${saveButton(i)}</div>
 ${btn("detail", `<span>${esc(i.title)}</span>${icon("next")}`, "title")}${metaLine(i)}${flags(i)}${
    i.note ? `<p class="note">${esc(i.note)}</p>` : ""
  }${actions(i)}</article>`
}

function options(list, value, any = false) {
  return (any ? '<option value="">Any</option>' : "") +
    list.map((v) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(cap(v))}</option>`)
      .join(
        "",
      )
}
function syncBack() {
  if (!tg?.BackButton || !tg.isVersionAtLeast?.("6.1")) return
  if (sheet.open || route !== "feed" || day !== date) tg.BackButton.show()
  else tg.BackButton.hide()
}
function panel(title, content) {
  sheet.innerHTML = `<div class="split top"><h2 id="sheet-title">${esc(title)}</h2>${
    btn("close", icon("close"), "icon pale", aria("Close"))
  }</div><div id="sheet-status" role="status"></div>${content}`
  if (!sheet.open) sheet.showModal()
  sheet.scrollTop = 0
  syncBack()
}
function closeSheet() {
  dialogEpoch++
  active = null
  info = null
  if (sheet.open) sheet.close()
  sheet.replaceChildren()
  syncBack()
}
function back() {
  if (sheet.open) closeSheet()
  else if (pending.size) notify("Finishing your changes…")
  else if (settings?.back()) return
  else if (route !== "feed") go({ route: "feed" })
  else if (day !== date) openView({ day: date })
}
function filterPanel() {
  const all = listed()
  const kinds = new Set(all.map((i) => i.kind))
  const values = {
    category: [...new Set(all.map((i) => i.category || i.kind))].sort(),
    topic: [],
    company: [],
    location: [],
    intake: [],
    date: [],
    rating: ["interested", "pass", "unrated"],
    status: [...(route === "tracker" ? [] : ["none"]), ...new Set([...kinds].flatMap((k) => states[k]))],
  }
  const fields = []
  for (const k of Object.keys(values)) {
    if (!values[k].length) {
      values[k] = Array.from(new Set(all.flatMap((i) => k === "topic" ? i.topics : i[k]).filter(Boolean)))
        .sort()
    }
    if (!values[k].length) continue
    fields.push(
      `<label>${filterNames[k]}<select name="${k}">${
        options(values[k], filters[k], true)
      }</select></label>`,
    )
  }
  panel(
    "Filters",
    `<form id="filter-form"><div class="fields">${fields.join("")}</div>${
      route === "feed"
        ? `<label class="row"><input name="saved" type="checkbox" ${
          filters.saved ? "checked" : ""
        }>Only bookmarked listings</label>`
        : ""
    }
    <label class="row"><input name="open" type="checkbox" ${
      filters.open ? "checked" : ""
    }>Only confirmed upcoming deadlines</label>
 <div class="end">${btn("clear", "Clear all", "pale")}${
      btn("filter-apply", "Show results", "primary")
    }</div></form>`,
  )
}
function showProgress() {
  panel(
    "Learning progress",
    `<div class="rating-help">${learningSummary(progress, esc)}</div>`,
  )
}
const reasons = {
  random: "A random sample to check for opportunities you might otherwise miss.",
  uncertain: "A possible match. Your rating can help us check the fit.",
  protected: "Kept because of the programme or an upcoming deadline.",
  learned: "Suggested based on your past ratings.",
  baseline: "Selected using the preferences you had when this digest was sent.",
  organic: "From an earlier digest.",
}
function statusPicker(i) {
  return `<label>${
    i.kind === "event" ? "Event" : "Application"
  } status<select id="tracking"><option value="reset">Not tracked</option>${
    options(states[i.kind], i.tracking)
  }</select></label>`
}
function detailControls(i) {
  return `<div id="decision">${actions(i)}<div class="split">${
    btn(
      "save",
      icon("saved") + (i.saved ? "Remove from Saved" : "Save"),
      i.saved ? "blue" : "pale",
      aria(i.saved ? "Remove from Saved" : "Save", i.saved),
    )
  }
 ${i.rating != null ? btn("unrate", "Clear rating", "link") : ""}</div>${statusPicker(i)}</div>`
}
function showDetail(i) {
  const f = facts(i)
  const s = i.current || i
  const labels = [
    reasons[i.reason] || "From your delivered digest.",
    i.ranked
      ? "Personalised used your previous ratings to sort matches."
      : i.mode === "shadow"
      ? "Basic checked your words. Similar wording was tested separately."
      : i.mode === "rules"
      ? "Basic looked for the words you chose."
      : i.mode === "hybrid"
      ? "Smart looked for your words and, when available, related ideas."
      : null,
  ].filter(Boolean)
  panel(
    names[i.kind] + " · " + dateLabel(i.day, true),
    `<article data-id="${i.id}">
 <p>${esc(i.company)}</p><h2>${esc(i.title)}</h2>${metaLine(i)}${flags(i)}
 ${
      i.updated
        ? `<p class="plate">Updated since delivery · ${
          esc([s.title, s.company, s.location, s.date || s.intake].filter(Boolean).join(" · "))
        }</p>`
        : ""
    }
 ${detailControls(i)}
 <p class="note">${
      i.kind === "event"
        ? "Register on the organiser’s site. Updating your status here only changes your Tracker."
        : "Apply on the provider’s site. Updating your status here only changes your Tracker."
    }</p>
 <h3>Why it appeared</h3><p>${esc(labels.join(" "))}</p>
 ${i.topics.length ? `<p class="note">Topics · ${esc(i.topics.join(", "))}</p>` : ""}
 <h3>Deadline</h3><p>${
      f.due
        ? esc(dateLabel(f.due, true)) + (s.deadline_time
          ? " · " + esc(s.deadline_time)
          : " · Check the listing for the cutoff time and time zone.")
        : "Not listed"
    }</p>
 <h3>Eligibility & details</h3><p>${esc(i.note || "Check the listing for requirements.")}</p>
 <p class="note">${esc(i.employment)}</p>
 <h3>Original listing</h3><p>${esc(i.description || "No description was provided.")}</p>
 ${i.updated ? `<p>Original deadline · ${esc(i.deadline || "Not listed")}</p>` : ""}
 <h3>Sources</h3>${
      ["url", "source"].filter((k, n) => n === 0 || i.source !== i.url).map((k) =>
        target(i[k])
          ? btn("source", esc(new URL(i[k]).hostname) + icon("arrow"), "link", `data-field="${k}"`)
          : "<p>Link unavailable</p>"
      ).join("")
    }
 </article>`,
  )
}
async function detail(i) {
  generation++
  const rev = ++dialogEpoch
  active = i.id
  panel("Listing", '<div class="loading"></div>')
  try {
    const extra = await api({ op: "detail", batch: i.batch, id: i.id })
    if (dialogEpoch !== rev) return
    if (!pending.has(i.id) && extra.revision >= i.revision) {
      Object.assign(i, extra)
      results()
    }
    info = { ...extra, ...i }
    showDetail(info)
  } catch (e) {
    if (dialogEpoch === rev) {
      panel("Listing unavailable", empty("Try again", description(e), btn("detail", "Retry", "blue")))
    }
  }
}
function updateDetail(i) {
  const tracking = document.activeElement?.id === "tracking"
  $("#sheet .flags").outerHTML = flags(i)
  $("#decision").outerHTML = detailControls(i)
  if (tracking) $("#tracking").focus({ preventScroll: true })
}
function repaint(i) {
  const focus = document.activeElement?.dataset.act
  const wasInSheet = sheet.contains(document.activeElement)
  const y = scrollY
  results()
  if (active === i.id && $("#decision")) {
    updateDetail(i)
    if (info) Object.assign(info, i)
  }
  const parent = wasInSheet ? sheet : app
  if (focus) {
    parent.querySelector(`[data-id="${i.id}"] [data-act="${focus}"]`)?.focus({ preventScroll: true })
  }
  scrollTo(0, y)
}
function patchFor(action) {
  if (["yes", "pass", "clear"].includes(action)) {
    return { rating: action === "clear" ? null : action === "yes" }
  }
  if (["save", "unsave"].includes(action)) return { saved: action === "save" }
  return { tracking: action === "reset" ? null : action }
}
function confirmation(action) {
  if (action === "save") return "Added to Saved"
  if (action === "unsave") return "Removed from Saved"
  if (action === "clear") return "Rating cleared"
  if (action === "yes" || action === "pass") {
    return `Rated ${action === "yes" ? "Interested" : "Pass"}. Tap again to clear.`
  }
  return action === "reset" ? "Removed from Tracker" : `Tracker updated · ${cap(action)}`
}
async function mutate(i, action) {
  if (!i) return
  // A refresh started before this change must never overwrite its confirmation.
  generation++
  const id = i.id
  const queue = pending.get(id) || []
  queue.push(action)
  pending.set(id, queue)
  const original = { ...i }
  Object.assign(i, patchFor(action))
  repaint(i)
  if (queue.length > 1) return
  let baseline = original
  try {
    let confirmed
    while (queue.length) {
      const data = {
        op: "change",
        batch: i.batch,
        id,
        request: crypto.randomUUID(),
        action: queue[0],
        revision: baseline.revision,
      }
      let res
      try {
        res = await api(data)
      } catch (e) {
        if (["401", "403", "404", "409", "400"].includes(e.message)) throw e
        await delay(400)
        res = await api(data)
      }
      const p = progress.find((p) => p.kind === i.kind)
      if (p) p.labels += Number(res.state.rating != null) - Number(baseline.rating != null)
      baseline = { ...baseline, ...res.state }
      confirmed = queue.shift()
      Object.assign(i, baseline, ...queue.map(patchFor))
    }
    notify(confirmation(confirmed))
  } catch (e) {
    if (item(id) !== i) return
    try {
      const fresh = await api({ op: "detail", batch: i.batch, id })
      Object.assign(i, fresh)
    } catch {
      Object.assign(i, baseline)
    }
    if (item(id) === i) {
      notify(e.message === "409" ? description(e) : "Couldn’t confirm changes. Refresh to check.")
    }
  } finally {
    pending.delete(id)
    if (item(id) === i) repaint(i)
  }
}
function visit(url) {
  const safe = target(url)
  if (!safe) return notify("Link unavailable")
  try {
    remember()
    if (tg?.openLink) tg.openLink(safe)
    else window.open(safe, "_blank", "noopener,noreferrer")
  } catch {
    notify("Unable to open this link. Try the source instead.")
  }
}
function go(change) {
  if (pending.size) return notify("Finishing your changes…")
  openView(change).then(syncBack)
}
document.addEventListener("click", (e) => {
  const button = e.target.closest("button")
  if (!button || button.disabled || button.closest(".preferences")) return
  const a = button.dataset.act
  const i = item(button.closest("[data-id]")?.dataset.id || active)
  if (["feed", "history", "saved", "tracker", "settings"].includes(a)) return go({ route: a })
  if (a === "internship" || a === "event") return go({ kind: a })
  if (a === "today") return go({ route: "feed", day: date })
  if (a === "batch") {
    const b = meta.find((b) => b.batch === button.dataset.key)
    if (b) return go({ route: "feed", kind: b.kind, day: b.day })
  }
  if (a === "retry") {
    return go({ launch: route === "feed" && !!new URLSearchParams(location.search).get("batch") })
  }
  if (a === "close") return closeSheet()
  if (a === "filters") return filterPanel()
  if (a === "progress") return showProgress()
  if (a === "detail" && i) return detail(i)
  if (a === "save") return mutate(i, i.saved ? "unsave" : "save")
  if (a === "yes" || a === "pass" || a === "unrate") {
    return mutate(i, a === "unrate" || i.rating === (a === "yes") ? "clear" : a)
  }
  if (a === "visit") return visit(facts(i).url)
  if (a === "source") return visit(info?.[button.dataset.field])
  if (a === "more") slots += 20
  if (a === "due") filters = { soon: true, saved: true }
  if (a === "chip") {
    const key = button.dataset.filter
    filters[key] = !filters[key]
    slots = 20
  }
  if (a === "clear") {
    filters = {}
    q = ""
    $("#search").value = ""
    closeSheet()
    slots = 20
  }
  if (a === "filter-apply") {
    Object.assign(filters, Object.fromEntries(new FormData($("#filter-form"))), {
      open: $("#filter-form").elements.open.checked,
      saved: $("#filter-form").elements.saved?.checked || false,
    })
    closeSheet()
    slots = 20
  }
  results()
})
document.addEventListener("change", (e) => {
  if (e.target.id === "sort") {
    sort = e.target.value
    results()
  }
  if (e.target.id === "tracking") mutate(item(active), e.target.value)
})
sheet.addEventListener("cancel", (e) => {
  e.preventDefault()
  closeSheet()
})
sheet.addEventListener("click", (e) => {
  if (e.target === sheet && e.clientY < sheet.getBoundingClientRect().top) closeSheet()
})
function theme() {
  const dark = tg?.colorScheme
    ? tg.colorScheme === "dark"
    : matchMedia("(prefers-color-scheme:dark)").matches
  document.documentElement.classList.toggle("dark", dark)
}
async function resume() {
  if (busy || pending.size || failure || settings?.busy || (active && !info)) return
  const mark = ++generation
  try {
    const idx = await api({ op: "index" })
    if (generation !== mark || settings?.busy) return
    if (idx.editable !== editable || idx.onboarded !== onboarded) {
      // The profile was removed, created or switched to environment settings elsewhere.
      views.clear()
      restore()
      return openView({ route: "settings" }, false).then(syncBack)
    }
    if (settings) return // Keep in-progress edits. A stale save is rejected by the revision check.
    const list = await loadView(idx.batches)
    if (generation !== mark) return
    const y = scrollY
    const previousDate = date
    const countsChanged = idx.batches.length !== meta.length ||
      idx.batches.some((b, n) => b.batch !== meta[n].batch || b.total !== meta[n].total)
    progress = idx.progress
    setZone(idx.timezone)
    date = today()
    meta = idx.batches
    pool = list
    if (active && info) {
      const fresh = list.find((r) => r.id === active)
      if (!fresh || !listed().includes(fresh)) closeSheet()
      else {
        Object.assign(info, fresh)
        updateDetail(info)
      }
    }
    if (sheet.querySelector(".rating-help")) showProgress()
    if (countsChanged || previousDate !== date) draw()
    else results()
    scrollTo(0, y)
    syncBack()
  } catch {
    if (generation === mark) notify("Showing previous data. Reopen to refresh.")
  }
}
theme()
tg?.ready()
tg?.expand()
tg?.onEvent("themeChanged", theme)
tg?.BackButton?.onClick(back)
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) resume()
})
window.addEventListener("offline", () => notify("Offline · reconnect before making changes"))
window.addEventListener("online", () => failure ? go({}) : resume())
openView({ launch: true }, false).then(syncBack)
