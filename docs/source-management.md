# Singapore sources

Every new search starts with **INTERNSG** and **Wellfound Singapore** for work, plus **Luma Singapore** and **Meetup Singapore** for events. Users can describe their goals without knowing which sites to search. The collector prioritises relevant titles on the job boards, checks listing details against the profile and follows public pagination within a page budget. Profiles and search phrases stay on the runner. Publishers see which pages the runner visits.

## Advanced settings

In the Mini App, open **Settings → Advanced settings → Sources**. Leave Singapore selected to keep the general sites. You can add optional groups, paste a public listing page, or open **Source health & approvals** to inspect suggestions and pause a source. A school name helps determine eligibility. It does not subscribe you to campus feeds.

| Group | Profile key | Scope |
|---|---|---|
| General | `singapore` | The four default sites above |
| University | `nus` | NUS Hackers events and the NUS CFG internships page |
| Industry | `technology`, `finance`, `healthcare` | Optional employer boards. Listings still need Singapore eligibility |

The [Singapore pack](../sources/regions/singapore.tsv) lists the defaults. The collector reads the owner's `source_packs` and `custom_sources`, then synchronises its `sources` table. The next sync retires unapproved rows added directly to that table. An omitted pack list uses Singapore. An explicit empty list disables built-in groups for a custom-only setup.

## Add a source in Supabase

An owner using `PROFILE_SOURCE=database` can add sites without deploying a Mini App or changing application code. Complete onboarding and the [one-time test digest](getting-started.md#4-preview-and-request-a-digest) before adding custom sites. For optional groups, use the [group and preference example](configuration.md#change-options-in-supabase). For individual sites, follow the steps below. Test either change with the [regular collector preview](deployment.md#preview-and-activate).

1. Open **your dedicated OpportunityRadar project** in Supabase. Confirm the project reference, pause collection and open **SQL Editor → New query**. Keep the `opportunity_bot` schema private. No Data API grants or new keys are needed.
2. Run this read-only query. You should see one profile. If there are no rows, complete onboarding in the same project first.

```sql
SELECT revision, settings->'source_packs' AS groups,
       settings->'custom_sources' AS extra_sites,
       settings->'source_groups' AS site_types
FROM opportunity_bot.owner_profile
WHERE singleton;
```

3. Choose a public **list of opportunities** that anyone can read without signing in. Confirm the site permits automated access. Use an HTTPS address with a public hostname and simple path. Leave out search parameters, fragments, ports, credentials, IP addresses and individual application links. You can add up to 20 addresses of up to 400 characters each. The collector treats new sites as `portal` by default, so keep this site type enabled.
4. In the query below, replace `https://jobs.example.org/jobs` with that index. Run it once. It appends the address while preserving the existing groups, other answers, owner and alert settings. The returned row shows the new profile revision and addresses. No row means the profile is missing, the address is already present or the limit was reached.

```sql
WITH site(url) AS (VALUES ('https://jobs.example.org/jobs'::text))
UPDATE opportunity_bot.owner_profile AS p
SET settings = jsonb_set(
    p.settings, '{custom_sources}',
    coalesce(p.settings->'custom_sources', '[]'::jsonb) || jsonb_build_array(site.url)
)
FROM site
WHERE p.singleton AND p.settings->>'version' = '2'
  AND jsonb_array_length(coalesce(p.settings->'custom_sources', '[]'::jsonb)) < 20
  AND NOT EXISTS (
    SELECT FROM jsonb_array_elements_text(p.settings->'custom_sources') AS entry(url)
    WHERE lower(rtrim(entry.url, '/')) = lower(rtrim(site.url, '/'))
  )
RETURNING p.revision, p.settings->'custom_sources' AS extra_sites;
```

5. Reload any open settings form. Run **preview** with delivery off to check the saved profile and site. From a configured terminal, `python -m oppbot.profile` also checks the saved profile without contacting publishers. The next registry sync adds the source. Check the coverage report or Source health. A valid address may have no compatible listings or require a parser. If validation fails, remove the entry below before resuming collection.

To **remove** an added site, substitute the exact stored address, including any final slash. Removing a custom entry does not disable an enabled built-in group. To pause a built-in site use the health controls below.

```sql
WITH site(url) AS (VALUES ('https://jobs.example.org/jobs'::text))
UPDATE opportunity_bot.owner_profile AS p
SET settings = jsonb_set(p.settings, '{custom_sources}',
                         (p.settings->'custom_sources') - site.url)
FROM site
WHERE p.singleton AND (p.settings->'custom_sources') ? site.url
RETURNING p.revision, p.settings->'custom_sources' AS extra_sites;
```

For an environment-only profile, edit your existing private `MATCH_PROFILE` secret instead. Append the address to `custom_sources` and keep your other fields. The collector checks public DNS destinations and robots rules, limits redirects and restricts follow-up requests to index pagination and recognised listing paths. Known board adapters may use a publisher's dedicated API. A deployment using an outbound proxy must restrict the proxy to public destinations.

## Discovery

Only exact pre-reviewed discovery URLs can be validated automatically. For Singapore these include Eventbrite, Indeed, JobsDB and foundit. Each week the collector attempts at most ten candidates. A successfully validated recurring index starts weekly and switches to daily after yielding matches. Failed requests can be rechecked after seven days.

Other eligible links are suggestions. The collector records the first referring source and link label, with up to 20 suggestions per scan of each source and 100 pending in total. It never fetches a suggestion before approval. Check the full destination and whether it publishes recurring listings. Approve by adding its URL to `custom_sources` or using the Mini App. Dismiss irrelevant candidates. The next registry sync records the approval and its provenance. Removing a pack or custom approval retires its roots and clears their queues while retaining history. Manual pauses persist across restarts.

## Source health

With the private database and positive owner `TELEGRAM_CHAT_ID` configured, inspect status and last successful checks with `python -m oppbot sources`. Use the exact URL from the report for controls.

```sh
python -m oppbot sources --action disable --url https://jobs.example.org/jobs
python -m oppbot sources --action enable --url https://jobs.example.org/jobs
python -m oppbot sources --action retry --url https://jobs.example.org/jobs
python -m oppbot sources --action dismiss --url https://other.example.org/careers
```

Retry makes a source eligible for the next collection. It does not install an adapter. A blocked page may restrict automated reads. A partial check may retain a queue. A source marked `needs adapter` returned no recognised listing data or usable links. Navigation alone does not count as a working feed. Look at the health detail and respect publisher restrictions. A quiet index can legitimately have no openings.

The collector follows published links within a page and time budget. It can prioritise relevant INTERNSG postings beyond page one. Calendar entries use Singapore dates. Details from the same session can fill short descriptions. A listing can still be missed when a site is unavailable or a description lacks evidence. Check each publisher’s current terms before enabling it.
