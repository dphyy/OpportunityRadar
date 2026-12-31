// Transport guard for the v2 Python Profile. Only profile fields may enter owner_profile.
export const packs = ["singapore", "nus", "technology", "finance", "healthcare"]
const options = {
  categories: ["job", "internship", "event", "hackathon", "scholarship"],
  source_groups: ["portal", "directory", "calendar", "campus", "seasonal"],
  source_packs: packs,
  require_known: ["location", "schedule", "graduation", "degree", "authorisation"],
}
const choices = {
  experience: ["early", "any"],
  ai_mode: ["basic", "smart", "personalised"],
  remote: ["allow", "exclude", "only"],
  part_time: ["allow", "exclude", "only"],
  frequency: ["daily", "weekly", "off"],
}
const phrases = [
  "job_titles",
  "interests",
  "industries",
  "skills",
  "keywords",
  "descriptions",
  "preferred_employers",
  "excluded_employers",
  "excluded_keywords",
  "cities",
  "countries",
  "work_authorisation",
]
const record = (value) => value && typeof value === "object" && !Array.isArray(value)
const text = (value) => typeof value === "string" && value.length <= 400 && !value.includes("\0")
const integer = (value, lo, hi) => Number.isInteger(value) && value >= lo && value <= hi

function boundary(value, end) {
  if (
    typeof value !== "string" || !/^\d{4}-(?:0[1-9]|1[0-2])(?:-\d{2})?$/.test(value) ||
    value.startsWith("0000")
  ) return null
  const day = value.length === 7 ? value + "-01" : value
  const date = new Date(day + "T00:00:00Z")
  if (!Number.isFinite(date.valueOf()) || date.toISOString().slice(0, 10) !== day) return null
  if (value.length === 7 && end) date.setUTCMonth(date.getUTCMonth() + 1, 0)
  return date
}

function windowOK(w) {
  if (!record(w) || Object.keys(w).some((k) => !["type", "start", "end"].includes(k))) return false
  if (
    "type" in w && !["summer", "off-cycle", "custom", "fall", "autumn", "spring", "winter"].includes(w.type)
  ) return false
  const a = boundary(w.start, false), b = boundary(w.end, true)
  return a && b && a <= b
}

function publicIndex(value) {
  if (
    !text(value) || !/^https:\/\/[a-zA-Z0-9.-]+(?:\/[a-zA-Z0-9._~/-]*)?$/.test(value) ||
    /[\\?#@]|\/\.{1,2}(?:\/|$)/.test(value)
  ) return false
  try {
    const host = value.split("/")[2].toLowerCase()
    if (host.length > 253 || !/^[a-z]{2,63}$/.test(host.split(".").at(-1))) return false
    if (host.split(".").some((l) => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(l))) return false
    if (!host.includes(".") || /\.(?:localhost|local|lan|internal|invalid|home|onion)$/.test(host)) {
      return false
    }
    return new URL(value).hostname === host
  } catch {
    return false
  }
}

export function profileError(profile) {
  if (!record(profile) || profile.version !== 2) return "Send a version 2 profile."
  if (!Object.hasOwn(profile, "frequency")) return "Select a delivery frequency or pause delivery."
  for (const [name, value] of Object.entries(profile)) {
    if (name === "version") continue
    if (
      value === null && ["graduation_year", "source_packs", "work_authorisation", "ai_mode"].includes(name)
    ) continue
    if (["institution", "university", "degree_level", "field_of_study"].includes(name)) {
      if (!text(value)) return "Use up to 400 characters for education fields."
    } else if (["hybrid", "relocation", "full_time_jobs_only"].includes(name)) {
      if (typeof value !== "boolean") return "Select yes or no for your work preferences."
    } else if (name === "graduation_year") {
      if (!integer(value, 1900, 2200)) return "Enter a graduation year from 1900 to 2200."
    } else if (name === "weekday") {
      if (!integer(value, 0, 6)) return "Select a valid weekday."
    } else if (name === "timezone") {
      if (!text(value) || !/^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/.test(value)) {
        return "Select an IANA timezone."
      }
      try {
        new Intl.DateTimeFormat("en", { timeZone: value })
      } catch {
        return "Select an IANA timezone."
      }
    } else if (name === "delivery_time") {
      if (!text(value) || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)) return "Enter a time in HH:MM format."
    } else if (["windows", "part_time_windows"].includes(name)) {
      if (!Array.isArray(value) || !value.every(windowOK)) {
        return "Check your availability dates and their order."
      }
    } else if (Object.hasOwn(choices, name)) {
      if (!choices[name].includes(value)) return "Check the selected " + name.replaceAll("_", " ") + "."
    } else if (phrases.includes(name) || Object.hasOwn(options, name)) {
      if (
        !Array.isArray(value) || value.length > 100 ||
        !value.every((x) => text(x) && x.trim() && (!options[name] || options[name].includes(x)))
      ) {
        return "Check " + name.replaceAll("_", " ") + ". Use up to 100 entries of 400 characters each."
      }
    } else if (name === "custom_sources") {
      if (!Array.isArray(value) || value.length > 20 || !value.every(publicIndex)) {
        return "Use up to 20 public HTTPS indexes without credentials, ports, fragments or query strings."
      }
      if (new Set(value.map((x) => new URL(x).href.replace(/\/+$/, ""))).size !== value.length) {
        return "Remove duplicate sources."
      }
    } else return "This profile includes an unknown field. Reload before saving."
  }
  if ("university" in profile && "institution" in profile) return "Supply only one institution."
  if (profile.categories?.length === 0) return "Choose at least one opportunity type."
  if (profile.source_groups?.length === 0) return "Choose at least one type of site."
  if (profile.source_packs?.length === 0 && !profile.custom_sources?.length) {
    return "Select a group of sites or add a listing page."
  }
  return null
}
