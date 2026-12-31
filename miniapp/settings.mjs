const sections = [
  ["profile", "My profile", "person", "Education and experience", "Tell us about yourself"],
  [
    "interests",
    "Career interests",
    "interests",
    "Roles, skills and exclusions",
    "What would you like to find?",
  ],
  ["locations", "Work preferences", "pin", "Remote work and eligibility"],
  ["availability", "Availability", "calendar", "Full-time and part-time dates", "What works for you?"],
  ["notifications", "Notifications", "ring", "Telegram alerts and schedule"],
  ["privacy", "Privacy & data", "lock", "Export or delete your data"],
]
const advanced = [
  ["sources", "Sources", "compass", "Singapore sites and custom addresses"],
  ["learning", "Matching", "sparkle", "How we find relevant opportunities"],
]
const steps = ["profile", "interests", "availability", "review"]
const experience = {
  early: "Student or recent graduate",
  any: "Include experienced roles too",
}
const remote = {
  allow: "Include remote options",
  exclude: "Exclude remote options",
  only: "Remote only",
}
const hours = {
  allow: "Full-time or part-time",
  exclude: "Full-time only",
  only: "Part-time only",
}
const workChoices = {
  internship: ["Internships only", ["internship"]],
  job: ["Full-time jobs only", ["job"]],
  both: ["Both", ["internship", "job"]],
  neither: ["Neither", []],
}
const extras = {
  event: "Events",
  hackathon: "Hackathons",
  scholarship: "Scholarships",
}
const categories = { internship: "Internships", job: "Full-time jobs", ...extras }
const groups = {
  portal: "Job portals",
  calendar: "Calendars",
  campus: "Campus",
  directory: "Directories",
  seasonal: "Seasonal",
}
const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
const modes = {
  basic: ["Basic", "Looks for the words you enter, such as “graphic design”."],
  smart: ["Smart", "Also finds related ideas. A search for “graphic design” can match “visual design”."],
  personalised: [
    "Personalised",
    "Starts with Smart. If learning is enabled, your Interested and Pass ratings can improve the order of your results over time.",
  ],
}
const blank = () => ({
  version: 2,
  experience: "early",
  countries: ["Singapore"],
  cities: [],
  categories: ["event", "hackathon"],
  full_time_jobs_only: false,
  remote: "allow",
  hybrid: true,
  part_time: "allow",
  source_groups: Object.keys(groups),
  source_packs: ["singapore"],
  custom_sources: [],
  ai_mode: "smart",
  timezone: "Asia/Singapore",
  frequency: "off",
  weekday: 0,
  delivery_time: "07:30",
})
const cap = (s) => s ? s.charAt(0).toUpperCase() + s.slice(1) : ""
const channels = { internship: "Careers", event: "Events" }
const stages = {
  baseline: "Standard matching",
  rank: "Personalised ordering",
  filter: "Personalised filtering",
  optimise: "Fine-tuned filtering",
}
export function learningSummary(progress, esc) {
  return `<p class="pref-hint">Rate a listing with Interested or Pass. Tap again to clear your rating. Saving or tracking a listing doesn’t count as a rating.</p>` +
    Object.entries(channels).map(([kind, name]) => {
      const p = progress.find((x) => x.kind === kind)
      const minimum = Number(p?.rank_min) || 50, labels = Number(p?.labels || 0)
      return `<div class="meter"><div class="split"><b>${name}</b><small>${labels} ${
        labels === 1 ? "rating" : "ratings"
      }</small></div>
        <progress max="${minimum}" value="${
        Math.min(labels, minimum)
      }" aria-label="${name} ratings"></progress>
        <small>Testing starts with at least ${minimum} ratings.</small>
        ${
        p?.evaluated
          ? `<small>${esc(stages[p.stage] || stages.baseline)} · Last checked ${esc(p.evaluated)}</small>`
          : ""
      }
      </div>`
    }).join("") +
    `<p class="pref-hint">With Personalised matching and weekly learning enabled, we test ratings from different days. Results change only after repeated tests show an improvement.</p>`
}
const packName = (key) => ({ singapore: "Singapore · general", nus: "NUS" }[key] || cap(key))
const split = (v, sep) => Array.from(new Set(v.split(sep).map((s) => s.trim()).filter(Boolean)))

export function settingsView({ data, api, icon, esc, btn, notify, nav, description, onboarding, refresh }) {
  const {
    editable,
    onboarded,
    revision,
    profile,
    progress = [],
    history = [],
    sources = [],
  } = data
  const initial = onboarded ? { ...profile, version: 2 } : blank()
  if (onboarded) {
    initial.frequency ??= "off"
    initial.experience ??= "early"
    initial.categories ??= ["internship", "event", "hackathon"]
    initial.source_packs ??= ["singapore"]
    initial.university ??= initial.institution
    delete initial.institution
  }
  // Registry sync marks approvals on the next scan. Hide a site as soon as it is saved.
  const candidates = (data.candidates || []).filter((site) => !initial.custom_sources?.includes(site.url))
  let draft = { ...initial }, current = onboarding ? steps[0] : "home"
  let root, busy = false, download, answeredWork = false
  const button = (action, label, style = "pale", value = "") =>
    btn(action, label, style, `data-value="${esc(value)}"`)
  const field = (name, label, attrs = "", fallback = "") =>
    `<label>${label}<input name="${name}" value="${esc(draft[name] ?? fallback)}" ${attrs}></label>`
  const list = (name, label, hint = "", lines = false) =>
    `<label>${label}<textarea name="${name}" rows="${lines ? 3 : 2}" placeholder="${
      esc(hint)
    }" data-list="${lines ? "lines" : "words"}">${
      esc((draft[name] || []).join(lines ? "\n" : ", "))
    }</textarea></label>`
  const choose = (name, label, choices, fallback) =>
    `<label>${label}<select name="${name}">${
      Object.entries(choices).map(([v, text]) =>
        `<option value="${esc(v)}" ${String(draft[name] ?? fallback) === v ? "selected" : ""}>${
          esc(text)
        }</option>`
      ).join("")
    }</select></label>`
  const toggle = (name, label, checked = draft[name]) =>
    `<label class="pref-toggle"><input type="checkbox" name="${name}" ${
      checked ? "checked" : ""
    }>${label}</label>`
  const checks = (name, title, choices, values = draft[name] || []) =>
    `<fieldset data-multiple="${name}"><legend>${title}</legend><div class="pref-options">${
      Object.entries(choices).map(([k, t]) =>
        `<label><input type="checkbox" name="${name}" value="${esc(k)}" ${
          values.includes(k) ? "checked" : ""
        }><span>${esc(t)}</span></label>`
      ).join("")
    }</div></fieldset>`
  const hint = (text) => `<p class="pref-hint">${esc(text)}</p>`
  const title = (text) => `<h3>${esc(text)}</h3>`
  function dates(w = {}) {
    return `<section class="period">
    ${
      ["start", "end"].map((key) =>
        `<label>${cap(key)}<input data-date="${key}" value="${
          esc(w[key])
        }" placeholder="2031-01" required pattern="[0-9]{4}-[0-9]{2}(-[0-9]{2})?" title="Use YYYY-MM or YYYY-MM-DD"></label>`
      ).join("")
    }
    ${
      onboarding
        ? ""
        : `<label>Term<select data-date="type">${
          ["custom", "summer", "spring", "autumn", "fall", "winter", "off-cycle"].map((t) =>
            `<option ${w.type === t ? "selected" : ""} value="${t}">${cap(t)}</option>`
          ).join("")
        }</select></label>`
    }${button("remove", "Remove", "link")}</section>`
  }
  function windows(key, label) {
    return `<fieldset data-dates="${key}"><legend>${label}</legend>${
      (draft[key] || []).map(dates).join("")
    }${button("add", "+ Add dates", "blue wide", key)}</fieldset>`
  }
  function availability() {
    const dates =
      hint("Leave blank if you’re flexible. Enter a month such as 2031-05 or a date such as 2031-05-15.") +
      windows("windows", "Full-time periods") +
      (jobsOnly() ? "" : windows("part_time_windows", "Part-time periods"))
    if (!onboarding) return dates
    const hasDates = draft.windows?.length || draft.part_time_windows?.length
    return `<details ${
      hasDates ? "open" : ""
    }><summary>Available dates (optional)</summary>${dates}</details>`
  }
  const work = () => draft.categories.some((k) => ["internship", "job"].includes(k))
  const jobsOnly = () => draft.full_time_jobs_only && !draft.categories.includes("internship")
  const legacyJobs = () => draft.categories.includes("job") && !draft.full_time_jobs_only
  const hoursLabel = () => legacyJobs() ? "Working hours" : "Internship hours"
  function workQuestion() {
    // A saved job filter from before the full-time choice may include part-time jobs.
    // Leave it untouched unless the owner explicitly chooses a new work preference.
    const previous = legacyJobs()
    const selected = !previous && (!onboarding || answeredWork)
    return `<fieldset><legend>Which work opportunities should we look for?</legend>
      <div class="pref-options work-options">${
      Object.entries(workChoices).map(([key, [label, types]]) => {
        const checked = selected &&
          ["internship", "job"].every((type) => draft.categories.includes(type) === types.includes(type))
        return `<label><input type="radio" name="work" value="${key}" ${checked ? "checked" : ""} ${
          previous ? "" : "required"
        }><span>${label}</span></label>`
      }).join("")
    }</div></fieldset>` +
      (previous
        ? hint("Your saved job search keeps its existing hours until you choose an option above.")
        : hint("Choose Neither if you only want events, hackathons or scholarships."))
  }
  const careerStage = () =>
    choose("experience", "Which roles should we include?", experience, "early") +
    hint(
      "For students and recent graduates, we skip senior roles and jobs requiring more than two years of experience.",
    )
  const arrangement = () =>
    choose("remote", "Remote options", remote, "allow") +
    toggle("hybrid", "Include hybrid options", draft.hybrid ?? true)
  function editor() {
    switch (current) {
      case "profile":
        return hint(
          "We’ll look for opportunities in Singapore. You can leave your education details blank.",
        ) +
          (onboarding || !work() ? "" : careerStage()) +
          field("university", "School or university", 'maxlength="400"') +
          field("field_of_study", "Field of study", 'maxlength="400"') +
          field(
            "degree_level",
            "Qualification",
            'placeholder="Diploma, bachelor’s degree…" maxlength="400"',
          ) +
          field(
            "graduation_year",
            "Graduation year",
            'type="number" min="1900" max="2200" placeholder="2031"',
          )
      case "interests":
        return workQuestion() +
          checks("categories", "Other opportunities (choose any)", extras) +
          list("interests", "Roles, topics or skills", "Product design, illustration, user research") +
          hint(
            onboarding
              ? "Separate interests with commas. Leave blank to use your field of study or explore broadly."
              : "Separate interests with commas. Changes apply to future searches.",
          ) +
          (onboarding ? "" : list("job_titles", "Preferred titles", "Junior designer, design intern") +
            list("skills", "Skills", "Typography, Figma") +
            `<details><summary>More matching options</summary>${
              list("industries", "Industries") + list("keywords", "Keywords") +
              list(
                "descriptions",
                "Describe your interests, one per line",
                "I enjoy designing visual identities for small businesses.",
                true,
              ) +
              list("preferred_employers", "Preferred employers") +
              list("excluded_employers", "Excluded employers") +
              list("excluded_keywords", "Excluded keywords")
            }</details>`)
      case "locations":
        return hint("We look for opportunities available in Singapore.") + arrangement() +
          `<details><summary>Eligibility requirements</summary>${
            list("cities", "Preferred areas in Singapore (optional)", "Jurong, Tampines") +
            list("work_authorisation", "Where are you authorised to work?", "Singapore") +
            toggle(
              "no_rights",
              "I currently have no work authorisation",
              draft.work_authorisation?.length === 0,
            ) +
            hint(
              "We keep uncertain matches and flag them. Exclude listings missing any selected details.",
            ) +
            checks("require_known", "Require confirmed details", {
              location: "Location",
              schedule: "Dates",
              graduation: "Graduation",
              degree: "Degree",
              authorisation: "Work rights",
            })
          }</details>`
      case "availability":
        if (onboarding && !work()) return arrangement()
        return (onboarding ? careerStage() + arrangement() : "") +
          (jobsOnly() ? "" : choose("part_time", hoursLabel(), hours, "allow")) +
          (draft.full_time_jobs_only ? hint("Job matches are full-time.") : "") + availability()
      case "sources":
        return hint(
          "Singapore covers general sites such as INTERNSG. You can add campus or industry sites here.",
        ) +
          checks(
            "source_packs",
            "Sites to search",
            Object.fromEntries(data.packs.map((k) => [k, packName(k)])),
          ) +
          list(
            "custom_sources",
            "Extra listing pages, one HTTPS address per line",
            "https://example.org/jobs",
            true,
          ) +
          hint("Use public listings only. Never paste tokens, account links or private addresses.") +
          checks(
            "source_groups",
            "Types of site to include",
            groups,
            draft.source_groups || Object.keys(groups),
          )
      case "learning":
        return hint("Every option checks your preferences and eligibility first.") +
          `<fieldset class="modes"><legend>How should we find matches?</legend>${
            Object.entries(modes).map(([k, [label, text]]) =>
              `<label><input type="radio" name="ai_mode" value="${k}" ${
                (draft.ai_mode || "basic") === k ? "checked" : ""
              }><span><strong>${label}</strong><small>${text}</small></span></label>`
            ).join("")
          }</fieldset>` +
          hint("If similar wording can’t be checked, we use Basic. Changing modes keeps your ratings.")
      case "notifications":
        return choose(
          "frequency",
          "Telegram alerts",
          { off: "Off", daily: "Daily", weekly: "Weekly" },
          "off",
        ) +
          `<div id="delivery">${
            choose("weekday", "Day of the week", days, 0) +
            field("delivery_time", "Earliest local delivery", 'type="time" required', "07:30")
          }</div>` +
          hint(
            `Times follow ${
              draft.timezone === "Asia/Singapore" ? "Singapore time" : draft.timezone || "Asia/Singapore"
            }. The bot must be set up to send alerts.`,
          )
      case "review":
        return hint(
          "Each search checks Singapore sites such as INTERNSG automatically. Smart matching looks for your words and related ideas.",
        ) +
          `<dl class="recap">${
            [
              [
                "Education",
                [draft.university, draft.field_of_study, draft.degree_level, draft.graduation_year]
                  .filter(Boolean).join(" · ") || "Skipped",
              ],
              ["Looking for", draft.categories.map((k) => categories[k]).join(", ")],
              ["Topics", draft.interests.join(", ") || draft.field_of_study || "Any"],
              ["Location", `Singapore · ${remote[draft.remote]}${draft.hybrid ? "" : " · No hybrid"}`],
              ...(work()
                ? [
                  ["Experience", experience[draft.experience]],
                  ...(jobsOnly() ? [] : [[hoursLabel(), hours[draft.part_time]]]),
                  [
                    "Availability",
                    [
                      ...draft.windows.map((w) => `Full-time ${w.start} – ${w.end}`),
                      ...(jobsOnly()
                        ? []
                        : draft.part_time_windows.map((w) => `Part-time ${w.start} – ${w.end}`)),
                    ].join(", ") || "Any dates",
                  ],
                ]
                : []),
            ].map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")
          }</dl>` +
          hint(
            "Alerts stay off. Saving sets up future searches. Your feed fills when your bot sends a digest.",
          )
    }
  }
  function home() {
    const banner = !editable
      ? hint(
        "This deployment uses a private environment profile. Matching and source changes are managed by the operator.",
      )
      : !onboarded
      ? button("setup", "Set up your radar", "primary wide")
      : ""
    const menu = (items) =>
      `<div class="pref-menu">${
        items.map(([key, name, path, detail], i) => {
          if ((!editable || !onboarded) && !["privacy", "sources", "learning"].includes(key)) return ""
          if (key === "availability" && !work()) return ""
          if (key === "availability" && jobsOnly()) detail = "Full-time dates"
          if (key === "profile" && !work()) detail = "Education"
          if (key === "interests") {
            detail = draft.categories.map((k) => k === "job" && legacyJobs() ? "Jobs" : categories[k]).join(
              " · ",
            )
          }
          if (key === "notifications") detail = `Telegram alerts · ${cap(draft.frequency)}`
          if (key === "sources" && candidates.length) {
            detail = `${candidates.length} ${candidates.length === 1 ? "site" : "sites"} to review`
          }
          if (key === "learning" && data.mode) detail = `${cap(data.mode)} · Learning progress`
          return button(
            "open",
            `<span class="mono t${i % 4}">${icon(path)}</span><span>${name}<small>${
              esc(detail)
            }</small></span>${icon("next")}`,
            "pref-row",
            key,
          )
        }).join("")
      }</div>`
    return `<div class="kicker">Your radar</div><h1>Settings</h1>${banner}` +
      menu(sections) + title("Advanced settings") + menu(advanced)
  }
  function learning() {
    return title("Learning progress") +
      learningSummary(progress, esc) +
      `<details><summary>Learning history</summary>${
        history.length
          ? history.map((h) => hint(`${h.week} · ${channels[h.kind]} · ${h.decision}`)).join("")
          : hint("No weekly evaluations recorded.")
      }</details>` +
      button("open", "Reset personalisation", "link", "reset")
  }
  function health() {
    const writable = editable && onboarded
    const stamp = (value) =>
      value
        ? new Date(value).toLocaleDateString("en-SG", { timeZone: initial.timezone || "Asia/Singapore" })
        : "Never"
    return title(`Review suggested sites · ${candidates.length}`) +
      hint("Approve only sites you trust. Approval adds the address to your custom indexes.") +
      candidates.map((s, i) =>
        `<div class="source"><strong>${esc(s.label || "New listing index")}</strong>${
          hint(s.url) + hint("Found on " + s.parent)
        }
      ${
          writable
            ? button("approve", "Approve", "blue", i) + button("dismiss", "Dismiss", "link", i)
            : ""
        }</div>`
      ).join("") +
      title(`Source health · ${sources.length}`) +
      (sources.length
        ? sources.map((s, i) =>
          `<details><summary>${esc(s.publisher)} · ${esc(s.disabled ? "Disabled" : s.status)}</summary>
      ${
            hint(s.url) + hint(s.detail || "No report yet") +
            hint(`Last checked ${stamp(s.checked_at)} · Last success ${stamp(s.success_at)}`)
          }
      ${
            writable
              ? button(s.disabled ? "enable" : "disable", s.disabled ? "Enable" : "Disable", "pale", i) +
                (s.disabled ? "" : button("retry", "Retry next scan", "link", i))
              : ""
          }</details>`
        ).join("")
        : hint("Source checks appear after collection."))
  }
  function privacy() {
    if (current === "privacy") {
      return hint(
        "Your private deployment stores settings, recommendations, ratings and tracking. Keep exports in a safe place.",
      ) +
        button("export", "Export my data", "blue wide") + '<div id="download"></div>' +
        button("open", "Reset personalisation", "pale wide", "reset") +
        button("open", "Delete my data", "danger wide", "delete")
    }
    const confirmation = current.toUpperCase()
    return hint(
      current === "reset"
        ? "Clear your ratings and learned models permanently. Tracking, saved items and delivery history stay intact."
        : "This permanently deletes your profile, recommendations, ratings, tracking and delivery history. Past listings may be sent again. Stop schedules first. Telegram messages and environment settings stay unchanged.",
    ) +
      `<form id="confirm"><label>Type ${confirmation} to confirm<input name="confirm" autocomplete="off" required pattern="${confirmation}"></label>
      <button type="submit" class="danger wide">${
        current === "reset" ? "Reset personalisation" : "Delete my data"
      }</button></form>`
  }
  function render() {
    const index = steps.indexOf(current)
    nav.hidden = current !== "home"
    const section = [...sections, ...advanced].find(([k]) => k === current)
    const heading = {
      review: "Review your choices",
      health: "Source activity",
      reset: "Reset personalisation",
      delete: "Delete my data",
    }[current] || section?.[onboarding ? 4 : 1]
    const form = editable && (onboarding ? index >= 0 : onboarded && section && current !== "privacy")
    let content = ""
    if (current === "home") content = home()
    else {
      content = `<div class="pref-heading">${button("back", icon("back") + " Back", "link")}${
        onboarding ? `<b>Step ${index + 1} of ${steps.length}</b>` : ""
      }</div>
      ${onboarding ? `<progress max="${steps.length}" value="${index + 1}"></progress>` : ""}
      <h1 tabindex="-1">${heading}</h1>`
      if (current === "sources" && !onboarding) {
        content += button("open", `Source health & approvals ${icon("next")}`, "blue wide", "health")
      }
      if (form) {
        content +=
          `<form id="preferences" autocomplete="off">${editor()}<button class="primary wide" type="submit">${
            onboarding ? (current === "review" ? "Save profile" : "Continue") : "Save changes"
          }</button></form>`
      }
      if (current === "learning" && !onboarding) content += learning()
      if (current === "health") content += health()
      if (["privacy", "delete", "reset"].includes(current)) content += privacy()
    }
    if (download) {
      URL.revokeObjectURL(download)
      download = undefined
    }
    root.innerHTML = `${content}<div role="alert" class="pref-error"></div>`
    adjust()
    root.querySelector("h1").focus({ preventScroll: true })
    scrollTo(0, 0)
  }
  function adjust() {
    const form = root.querySelector("#preferences")
    if (!form) return
    if (current === "notifications") {
      root.querySelector("#delivery").hidden = form.frequency.value === "off"
      form.weekday.parentElement.hidden = form.frequency.value !== "weekly"
    }
    if (current === "locations") form.work_authorisation.disabled = form.no_rights.checked
  }
  function read(form) {
    const p = { ...draft }, entries = new FormData(form)
    for (const el of form.elements) {
      if (!el.name || el.closest("[data-multiple]") || el.type === "radio" && !el.checked) continue
      const name = el.name, v = el.value.trim()
      p[name] = el.dataset.list
        ? split(v, el.dataset.list === "lines" ? /\n/ : /[,\n]/)
        : el.type === "checkbox"
        ? el.checked
        : name === "weekday" || name === "graduation_year"
        ? v ? Number(v) : null
        : v
    }
    for (const group of form.querySelectorAll("[data-multiple]")) {
      p[group.dataset.multiple] = entries.getAll(group.dataset.multiple)
    }
    for (const group of form.querySelectorAll("[data-dates]")) {
      p[group.dataset.dates] = Array.from(
        group.querySelectorAll(".period"),
        (row) =>
          Object.fromEntries(
            Array.from(row.querySelectorAll("[data-date]"), (el) => [el.dataset.date, el.value]),
          ),
      )
    }
    if (current === "locations") {
      p.work_authorisation = p.no_rights ? [] : p.work_authorisation.length ? p.work_authorisation : null
      delete p.no_rights
    }
    if (current === "interests") {
      const choice = entries.get("work")
      answeredWork = !!choice
      if (choice) {
        p.categories.unshift(...workChoices[choice][1])
        p.full_time_jobs_only = p.categories.includes("job")
      } else if (legacyJobs()) {
        p.categories.unshift(...draft.categories.filter((k) => k === "job" || k === "internship"))
      }
      delete p.work
    }
    return p
  }
  function validate(p) {
    if (current === "interests" && !p.categories.length) return "Choose at least one opportunity type."
    if (current === "availability" && (!onboarding || work())) {
      for (const w of [...p.windows, ...(jobsOnly() ? [] : p.part_time_windows)]) {
        for (const t of [w.start, w.end]) {
          const date = t.length === 7 ? t + "-01" : t
          if (!Number.isFinite(Date.parse(date)) || new Date(date).toISOString().slice(0, 10) !== date) {
            return "Enter a valid calendar date."
          }
        }
        if (w.start > (w.end.length === 7 ? w.end + "-31" : w.end)) {
          return "Each period must start before it ends."
        }
      }
    }
    if (current === "sources") {
      if (!p.source_groups.length) return "Select at least one source group."
      if (p.source_packs?.length === 0 && !p.custom_sources.length) {
        return "Select a group of sites or add a listing page."
      }
      if (p.custom_sources.length > 20 || p.custom_sources.some((u) => !/^https:\/\/[^?#@\s]+$/i.test(u))) {
        return "Enter up to 20 public HTTPS addresses without credentials, queries or fragments."
      }
    }
  }
  function back() {
    if (current === "home") return false
    if (busy) return true
    if (onboarding) {
      if (current !== "review") draft = read(root.querySelector("form"))
      const i = steps.indexOf(current)
      if (i > 0) current = steps[i - 1]
      else {
        onboarding = false
        current = "home"
      }
    } else {
      current = ({ health: "sources", delete: "privacy", reset: "privacy" })[current] || "home"
      draft = { ...initial }
    }
    render()
    return true
  }
  function warn(message) {
    const status = root.querySelector(".pref-error")
    status.textContent = message
    status.scrollIntoView({ block: "nearest" })
  }
  async function send(input, notice, home = false) {
    busy = true
    root.inert = true
    root.setAttribute("aria-busy", "true")
    try {
      const response = await api(input)
      if (input.action === "export") {
        if (download) URL.revokeObjectURL(download)
        download = URL.createObjectURL(
          new Blob([JSON.stringify(response, null, 2)], { type: "application/json" }),
        )
        root.querySelector("#download").innerHTML =
          `<a href="${download}" download="opportunities.json">Download private JSON file</a>`
        return
      }
    } catch (e) {
      if (e.message === "409") {
        warn(
          "A job is running or settings changed elsewhere. Retry in a moment or reload to discard your edits.",
        )
        root.querySelector(".pref-error").insertAdjacentHTML(
          "beforeend",
          button("reload", "Reload settings", "pale wide"),
        )
      } else {
        warn(
          e.detail ||
            ({
              "400": "Check your profile or confirmation and try again.",
              "413": "Profile too large. Shorten some entries and retry.",
            }[e.message] || description(e)),
        )
      }
      return
    } finally {
      busy = false
      root.inert = false
      root.setAttribute("aria-busy", "false")
    }
    notify(notice)
    refresh(home)
  }
  function save(p) {
    send(
      {
        op: "saveProfile",
        profile: p,
        revision,
        activate: p.frequency !== "off" && current === "notifications",
      },
      "Preferences saved",
      onboarding,
    )
  }
  function submit(event) {
    event.preventDefault()
    if (busy) return
    if (event.target.id === "confirm") {
      return send(
        { op: "privacy", action: current, confirm: event.target.elements.confirm.value },
        current === "reset" ? "Learning reset" : "Data deleted",
      )
    }
    const p = read(event.target)
    const issue = validate(p)
    if (issue) {
      if (onboarding && current === "availability") event.target.querySelector("details").open = true
      return warn(issue)
    }
    if (onboarding && current === "review" && (!work() || jobsOnly())) {
      // The owner may have gone back and removed jobs and internships.
      if (!work()) {
        delete p.windows
        p.experience = "early"
      }
      delete p.part_time_windows
      p.part_time = "allow"
    }
    draft = p
    if (!onboarding || current === "review") return save(p)
    current = steps[steps.indexOf(current) + 1]
    render()
  }
  function click(event) {
    event.stopPropagation()
    const b = event.target.closest("button")
    if (!b || busy) return
    const { act, value } = b.dataset
    if (act === "back") return back()
    if (act === "reload") return refresh(false)
    if (act === "open") {
      current = value
      render()
    }
    if (act === "setup") {
      onboarding = true
      current = steps[0]
      render()
    }
    if (act === "add") {
      b.insertAdjacentHTML("beforebegin", dates())
      b.previousElementSibling.querySelector("input").focus()
    }
    if (act === "remove") b.closest(".period").remove()
    if (act === "export") send({ op: "privacy", action: "export" })
    if (act === "approve") {
      save({
        ...initial,
        custom_sources: [...new Set([...(initial.custom_sources || []), candidates[value].url])],
      })
    }
    if (["dismiss", "disable", "enable", "retry"].includes(act)) {
      const { url } = act === "dismiss" ? candidates[value] : sources[value]
      send({ op: "source", url, action: act }, "Source updated")
    }
  }
  return {
    mount(target) {
      root = target
      root.className = "preferences"
      root.onclick = click
      root.onsubmit = submit
      root.onchange = adjust
      render()
    },
    get busy() {
      return busy
    },
    back,
    destroy() {
      if (download) URL.revokeObjectURL(download)
    },
  }
}
