import { packs, profileError } from "../supabase/functions/miniapp/profile.mjs"
import { createRequire } from "node:module"

import assert from "node:assert/strict"
import { randomUUID } from "node:crypto"
const { chromium } = createRequire(import.meta.url)("playwright-core")
const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(4000)
  let unavailable = false, expired = false, redirect = false, pausePage
  const errors = []
  page.on("pageerror", (err) => {
    errors.push(err.message)
    console.log(err.message.slice(0, 92))
  })
  // A fixed synthetic Singapore day also keeps the README screenshots reproducible.
  const day = "2031-05-05"
  await page.clock.setFixedTime(new Date(day + "T02:00:00Z"))
  const shift = (n) => new Date(Date.parse(day) + n * 86400000).toISOString().slice(0, 10)
  const batches = [{ kind: "internship", batch: randomUUID(), day, total: 123 }, {
    kind: "event",
    batch: randomUUID(),
    day,
    total: 3,
  }, { kind: "event", batch: randomUUID(), day: shift(-8), total: 1 }]
  const rows = batches.flatMap((b) =>
    Array.from({ length: b.total }, (_, i) => ({
      ...b,
      category: b.kind === "event" ? "hackathon" : i === 1 ? "job" : "internship",
      id: randomUUID(),
      position: i + 1,
      company: ["Harbor Analytics", "Orchid Labs", "Cobalt Capital", "星空科技"][i % 4],
      location: i % 2 ? "Singapore · Hybrid" : "Singapore",
      topics: ["Data & AI"],
      title: b.kind === "event"
        ? "Singapore Data Hackathon"
        : i === 1
        ? "Graduate Data Analyst"
        : i === 4
        ? "人工智能".repeat(45)
        : [
          "Machine Learning Intern",
          "Data Science Intern",
          "Quantitative Research Intern",
          "Data Analyst Intern",
        ][i % 4],
      url: "https://example.org/jobs",
      deadline: shift(1 + i * 2),
      intake: b.kind === "event" ? "" : i === 1 ? "Full-time" : "Summer 2031",
      reason: "baseline",
      mode: "hybrid",
      remote: i % 2 === 1,
      part: i === 3,
      saved: false,
      rating: (b.kind === "event" ? i >= 1 : i >= 92) ? i % 2 === 0 : null,
      tracking: null,
      revision: 0,
      description: "Eligibility <script>notMarkup()</script>",
      note: i === 3 ? "Part-time" : "",
    }))
  )
  let editable = false, profile = null, revision = 0, lastAction
  const candidate = {
    label: "College fair <untrusted>",
    url: "https://example.org/fairs",
    parent: "https://example.org/jobs",
  }
  const source = {
    url: "https://example.org/jobs",
    publisher: "Example jobs",
    status: "blocked",
    detail: "No response",
  }
  await page.route("**/*", async (r) => {
    const url = new URL(r.request().url())
    if (url.hostname === "telegram.org") {
      return r.fulfill({
        contentType: "application/javascript",
        body:
          `window.Telegram={WebApp:{initData:"synthetic",ready(){},expand(){},isVersionAtLeast(){return true},BackButton:{show(){},hide(){},onClick(f){window.back=f}},onEvent(){},openLink(u){window.opened=u}}}`,
      })
    }
    if (url.hostname === "local.example") {
      const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1)
      return r.fulfill({
        path: "miniapp/dist/" + name,
        contentType: name.endsWith(".mjs")
          ? "application/javascript"
          : name.endsWith(".css")
          ? "text/css"
          : "text/html",
      })
    }
    if (url.hostname !== "example.invalid") return r.abort()
    if (unavailable) return r.abort()
    if (expired) {
      return r.fulfill({ status: 401, json: {}, headers: { "access-control-allow-origin": "*" } })
    }
    if (url.pathname === "/unexpected") {
      errors.push("Private payload followed a redirect")
      return r.abort()
    }
    if (redirect) {
      return r.fulfill({
        status: 307,
        headers: { location: "/unexpected", "access-control-allow-origin": "*" },
      })
    }
    const input = r.request().postDataJSON()
    const found = rows.find((i) => i.id === input.id)
    let out
    const flags = {
      editable,
      onboarded: !editable || !!profile,
      progress: ["internship", "event"].map((kind) => ({
        kind,
        labels: rows.filter((r) => r.kind === kind && r.rating != null).length,
        stage: "baseline",
      })),
      mode: profile?.ai_mode || "basic",
      timezone: "Asia/Singapore",
    }
    if (input.op === "index") out = { ...flags, batches }
    if (input.op === "settings") {
      out = {
        ...flags,
        profile: profile || {},
        revision,
        packs,
        sources: [source],
        candidates: [candidate],
        history: [{ kind: "event", week: day, decision: "hold" }],
      }
    }
    if (input.op === "saveProfile") {
      assert.equal(input.revision, revision)
      assert.equal(profileError(input.profile), null)
      profile = input.profile
      out = { revision: ++revision }
    }
    if (input.op === "privacy" || input.op === "source") {
      lastAction = input
      out = { ok: true }
    }
    if (input.op === "page") {
      const pool = rows.filter((i) =>
        input.batch === "library" ? i.saved || i.tracking : i.batch === input.batch
      )
      out = {
        items: pool.slice(input.after, input.after + 50),
        next: pool.length > input.after + 50 ? input.after + 50 : null,
      }
      if (pausePage) {
        out = structuredClone(out)
        const pause = pausePage
        pausePage = null
        await pause()
      }
    }
    if (input.op === "detail") out = found
    if (input.op === "change") {
      found.revision++
      if (input.action === "save" || input.action === "unsave") found.saved = input.action === "save"
      else if (["yes", "pass", "clear"].includes(input.action)) {
        found.rating = input.action === "clear" ? null : input.action === "yes"
      } else found.tracking = input.action === "reset" ? null : input.action
      out = {
        state: {
          saved: found.saved,
          revision: found.revision,
          tracking: found.tracking,
          rating: found.rating,
        },
      }
    }
    return r.fulfill({ json: out, headers: { "access-control-allow-origin": "*" } })
  })
  const click = async (action) => page.locator('[data-act="' + action + '"]:visible').first().click()
  const check = async () =>
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  const screenshot = async (name) => {
    if (process.env.SCREENSHOT_DIR) {
      await page.locator("#toast:empty").waitFor({ state: "attached", timeout: 6000 })
      await page.mouse.move(0, 0)
      await page.evaluate(() => {
        document.activeElement.blur()
        scrollTo(0, 0)
      })
      await page.screenshot({
        fullPage: name === "learning" || name === "onboarding",
        path: process.env.SCREENSHOT_DIR + "/" + name + ".png",
        animations: "disabled",
      })
    }
  }
  for (const [width, height, scheme] of [[390, 844, "light"], [320, 640, "dark"], [1100, 830, "light"]]) {
    await page.setViewportSize({ width, height })
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto("https://local.example/?batch=" + batches[0].batch)
    await page.locator(".card").first().waitFor()
    const job = page.locator(".card").nth(1)
    await job.getByText("Job", { exact: true }).waitFor()
    await job.getByText("Graduate Data Analyst").waitFor()
    assert.equal(await page.locator("#chips").evaluate((el) => el.scrollWidth <= el.clientWidth), true)
    await check()

    await click("detail")
    await page.locator("#tracking").waitFor()
    await page.getByText("Smart looked for your words", { exact: false }).waitFor()

    await check()
    await page.evaluate(() => window.back())
  }
  await click("yes")
  await page.locator("#toast").getByText("Rated Interested", { exact: false }).waitFor()
  await click("yes")
  await page.locator("#toast").getByText("Rating cleared").waitFor()
  await click("yes")
  await page.locator("#toast").getByText("Rated Interested", { exact: false }).waitFor()
  await click("save")
  await page.locator("#toast").getByText("Added to Saved").waitFor()
  await click("visit")
  assert.equal(await page.evaluate(() => window.opened), "https://example.org/jobs")
  assert.equal(rows[0].tracking, null)
  await click("detail")
  await page.locator("#tracking").selectOption("interview")
  await page.locator("#sheet .flags").getByText("Interview").waitFor()
  await page.locator("#sheet-status").getByText("Tracker updated · Interview").waitFor()
  await page.evaluate(() => window.back())
  await page.setViewportSize({ width: 390, height: 844 })
  await screenshot("feed")
  await click("progress")
  await page.locator("#sheet").getByText("32 ratings").waitFor()
  await click("close")
  await click("saved")
  await page.locator(".card").first().waitFor()
  assert.equal(await page.locator(".card").count(), 1)
  await click("tracker")
  await page.locator(".card").first().waitFor()
  await click("feed")
  await page.locator("#search").fill("orchid")
  assert.equal(await page.locator(".card").count(), 20)
  await click("more")
  assert.equal(await page.locator(".card").count(), 31)
  await click("filters")
  await page.selectOption("select[name=topic]", "Data & AI")
  await click("filter-apply")
  await click("clear")
  await click("filters")
  await page.selectOption("select[name=category]", "job")
  await click("filter-apply")
  assert.equal(await page.locator(".card").count(), 1)
  await page.locator("#search").fill("internship")
  await page.getByText("Search only covers this digest.", { exact: false }).waitFor()
  await click("clear")
  await click("filters")
  await page.check("input[name=saved]")
  await click("filter-apply")
  assert.equal(await page.locator(".card").count(), 1)
  await click("clear")
  await click("history")
  await page.locator("[data-act=batch]").last().click()
  await page.locator(".card").first().waitFor()
  assert.equal(await page.locator(".card").count(), 1)
  await click("internship")
  await page.getByText("No career listings delivered").waitFor()
  await page.getByRole("button", { name: "View Events (1)" }).click()
  await page.getByText("Singapore Data Hackathon").waitFor()
  unavailable = true
  await click("history")
  await page.getByText("Unable to open").waitFor()
  unavailable = false
  await click("retry")
  await page.locator("[data-act=batch]").last().waitFor()
  await page.goto("https://local.example/?batch=" + batches[2].batch)
  await page.locator(".card").first().waitFor()
  assert.equal(await page.locator(".card").count(), 1)
  unavailable = true
  await click("save")
  await page.waitForTimeout(750)
  assert.equal(await page.locator("[data-act=save]").first().getAttribute("aria-pressed"), "false")
  unavailable = false
  const resume = () => page.evaluate(() => window.dispatchEvent(new Event("online")))
  // Delay a background refresh until a later save has already been acknowledged.
  const started = Promise.withResolvers(), release = Promise.withResolvers()
  pausePage = () => {
    started.resolve()
    return release.promise
  }
  await resume()
  await Promise.race([started.promise, page.waitForTimeout(4000)])
  await click("save")
  await page.locator("#toast").getByText("Added to Saved").waitFor()
  const late = page.waitForResponse((r) => r.request().postDataJSON()?.op === "page")
  release.resolve()
  await (await late).finished()
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
  assert.equal(await page.locator(".mark").first().getAttribute("aria-pressed"), "true")
  const event = rows.find((i) => i.batch === batches[2].batch)
  const originalDeadline = event.deadline
  event.deadline = "<em data-untrusted>Unknown</em>"
  await click("detail")
  await page.locator("#sheet p").filter({ hasText: "<em data-untrusted>" }).waitFor()
  assert.equal(await page.locator("#sheet [data-untrusted]").count(), 0)
  await click("close")
  assert.equal(await page.locator("#sheet > *").count(), 0)
  event.deadline = originalDeadline
  // A removed bookmark or digest must disappear even if its detail sheet was open.
  await click("saved")
  await page.getByText(event.title).click()
  await page.locator("#tracking").waitFor()
  event.saved = false
  await resume()
  await page.locator("#sheet").waitFor({ state: "hidden" })
  assert.equal(await page.getByText(event.title).count(), 0)
  await click("feed")
  await page.getByText(event.title).waitFor()
  const removed = batches.pop()
  await resume()
  await page.getByText("No events delivered").waitFor()
  batches.push(removed)
  await resume()
  await page.getByText(event.title).waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  const open = (key) => page.locator(`[data-act="open"][data-value="${key}"]`).click()
  const submit = () => page.locator(".preferences [type=submit]").click()
  await click("settings")
  await page.getByText("This deployment uses", { exact: false }).waitFor()
  assert.equal(await page.locator('[data-value="profile"]').count(), 0)
  editable = true
  await page.goto("https://local.example/")
  const setupStep = async (n) => {
    await page.getByText(`Step ${n} of 4`).waitFor()
    for (
      const field of [
        "cities",
        "countries",
        "source_packs",
        "custom_sources",
        "ai_mode",
        "timezone",
        "frequency",
      ]
    ) {
      assert.equal(await page.locator(`[name=${field}]`).count(), 0)
    }
    await check()
  }
  await setupStep(1)
  await page.fill("[name=university]", "Example University")
  await page.fill("[name=graduation_year]", "2032")
  await check()
  await submit()
  await setupStep(2)
  const workChoice = (choice) => page.locator(`[name=work][value=${choice}]`)
  assert.equal(await page.locator("[name=work]:checked").count(), 0)
  assert.equal(await page.locator("[name=work][required]").count(), 4)
  await submit()
  await setupStep(2)
  await workChoice("both").check()
  assert.deepEqual(
    await page.locator("[name=categories]:checked").evaluateAll((nodes) => nodes.map((el) => el.value)),
    ["event", "hackathon"],
  )
  await page.fill("[name=interests]", "Design, Illustration")
  await check()
  await screenshot("onboarding")
  await submit()
  await setupStep(3)
  assert.equal(await page.inputValue("[name=experience]"), "early")
  await page.getByLabel("Internship hours").selectOption("only")
  await page.getByText("Job matches are full-time.").waitFor()
  await page.selectOption("[name=remote]", "exclude")
  await page.getByText("Available dates (optional)").click()
  await click("add")
  await page.fill("[data-date=start]", "2031-08")
  await page.fill("[data-date=end]", "2031-06")
  await submit()
  await page.getByText("Each period", { exact: false }).waitFor()
  await page.fill("[data-date=end]", "2031-12")
  await submit()
  await setupStep(4)
  await page.getByText("Internships, Full-time jobs, Events, Hackathons").waitFor()
  await page.getByText("Part-time only").waitFor()
  await page.getByText("Review your choices").waitFor()
  await page.getByText("Alerts stay off.", { exact: false }).waitFor()
  await click("back")
  assert.equal(await page.inputValue("[data-date=end]"), "2031-12")
  await submit()
  await setupStep(4)
  await submit()
  await page.locator(".card").first().waitFor()
  assert.equal(profile.frequency, "off")
  assert.equal(profile.experience, "early")
  assert.equal(profile.full_time_jobs_only, true)
  assert.equal(profile.part_time, "only")
  assert.deepEqual(profile.categories, ["internship", "job", "event", "hackathon"])
  assert.equal(Object.hasOwn(profile, "work"), false)
  assert.equal(profile.ai_mode, "smart")
  assert.equal(profile.remote, "exclude")
  assert.equal(profile.timezone, "Asia/Singapore")
  assert.deepEqual(profile.countries, ["Singapore"])
  assert.deepEqual(profile.cities, [])
  assert.deepEqual(profile.source_packs, ["singapore"])
  assert.deepEqual(profile.custom_sources, [])
  assert.equal(profile.windows[0].end, "2031-12")
  assert.deepEqual(profile.interests, ["Design", "Illustration"])
  await click("settings")
  const settingsHome = () => page.getByText("Advanced settings").waitFor()
  await settingsHome()
  await page.getByText("Telegram alerts · Off").waitFor()
  await page.getByText("Internships · Full-time jobs · Events · Hackathons").waitFor()
  await page.setViewportSize({ width: 390, height: 900 })
  await screenshot("settings")
  await page.setViewportSize({ width: 390, height: 844 })
  await open("interests")
  assert.equal(await workChoice("both").isChecked(), true)
  await workChoice("job").check()
  await submit()
  await settingsHome()
  assert.deepEqual(profile.categories, ["job", "event", "hackathon"])
  assert.equal(profile.full_time_jobs_only, true)
  await open("availability")
  assert.equal(await page.locator("[name=part_time], [data-dates=part_time_windows]").count(), 0)
  await submit()
  await settingsHome()
  // An owner editing topics on an older, unrestricted job search keeps their hours.
  for (const legacy of [undefined, false]) {
    if (legacy === undefined) delete profile.full_time_jobs_only
    else profile.full_time_jobs_only = legacy
    await page.reload()
    await click("settings")
    await open("interests")
    await page.getByText("Your saved job search", { exact: false }).waitFor()
    await page.fill("[name=interests]", "Illustration")
    await submit()
    await settingsHome()
    assert.equal(profile.full_time_jobs_only, legacy)
    assert.deepEqual(profile.categories, ["job", "event", "hackathon"])
  }
  await open("interests")
  await workChoice("internship").check()
  await submit()
  await settingsHome()
  assert.deepEqual(profile.categories, ["internship", "event", "hackathon"])
  assert.equal(profile.full_time_jobs_only, false)
  await open("learning")
  await page.getByText("Learning progress").waitFor()
  await page.getByText("32 ratings").waitFor()
  assert.equal(await page.isChecked("[name=ai_mode][value=smart]"), true)
  await page.getByText("visual design", { exact: false }).waitFor()
  await check()
  await screenshot("learning")
  await page.check("[name=ai_mode][value=personalised]")
  await submit()
  await settingsHome()
  assert.equal(profile.ai_mode, "personalised")
  await open("profile")
  await page.selectOption("[name=experience]", "any")
  await submit()
  await settingsHome()
  assert.equal(profile.experience, "any")
  assert.equal(profile.frequency, "off")
  await open("locations")
  await page.getByText("Eligibility requirements").click()
  await page.fill("[name=cities]", "Jurong, Tampines")
  await submit()
  await settingsHome()
  assert.deepEqual(profile.cities, ["Jurong", "Tampines"])
  await open("sources")
  await page.uncheck("[name=source_packs][value=singapore]")
  await submit()
  await page.getByText("Select a group of sites", { exact: false }).waitFor()
  await page.check("[name=source_packs][value=singapore]")
  await page.check("[name=source_packs][value=nus]")
  await submit()
  await settingsHome()
  assert.deepEqual(profile.source_packs, ["singapore", "nus"])
  await open("notifications")
  assert.equal(await page.inputValue("[name=frequency]"), "off")
  await page.selectOption("[name=frequency]", "daily")
  await submit()
  await settingsHome()
  assert.equal(profile.frequency, "daily")
  await page.setViewportSize({ width: 320, height: 640 })
  await page.emulateMedia({ colorScheme: "dark" })
  for (
    const key of [
      "profile",
      "interests",
      "locations",
      "availability",
      "sources",
      "notifications",
      "learning",
    ]
  ) {
    await open(key)
    await check()
    await click("back")
  }
  await open("sources")
  await open("health")
  await check()
  await click("approve")
  await settingsHome()
  assert.deepEqual(profile.custom_sources, [candidate.url])
  assert.deepEqual(profile.source_packs, ["singapore", "nus"])
  await open("sources")
  await open("health")
  assert.equal(await page.locator("[data-act=approve]").count(), 0)
  await page.locator("summary").first().click()
  await click("retry")
  await settingsHome()
  assert.equal(lastAction.action, "retry")
  await open("privacy")
  await page.evaluate(() => {
    const revoke = URL.revokeObjectURL
    URL.revokeObjectURL = (url) => {
      window.revoked = url
      revoke(url)
    }
  })
  await click("export")
  await page.locator("#download a").waitFor()
  const download = await page.locator("#download a").getAttribute("href")
  expired = true
  await resume()
  await page.getByText("Open this digest again", { exact: false }).waitFor()
  assert.equal(await page.evaluate(() => window.revoked), download)
  assert.equal(await page.locator("#download a").count(), 0)
  expired = false
  redirect = true
  await click("retry")
  await page.getByText("Could not load the latest changes.", { exact: false }).waitFor()
  redirect = false
  await click("retry")
  await settingsHome()
  await open("privacy")
  for (const name of ["reset", "delete"]) {
    if (name === "delete") await open("privacy")
    await open(name)
    await submit()
    assert.notEqual(lastAction.action, name)
    await page.fill("[name=confirm]", name.toUpperCase())
    await submit()
    await settingsHome()
    assert.equal(lastAction.confirm, name.toUpperCase())
  }
  assert.deepEqual(errors, [])
  console.log("Browser checks passed")
} finally {
  await browser.close()
}
