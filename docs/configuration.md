# Configuring OpportunityRadar

[Telegram onboarding](getting-started.md) saves your profile in Supabase with Smart matching, Singapore time and alerts off. Use `PROFILE_SOURCE=database` in the [regular collector](deployment.md). Alternatively, use `PROFILE_SOURCE=environment` with a private `MATCH_PROFILE` JSON object. Run `python -m oppbot.profile` in your configured environment to check the selected profile. Database mode reads the saved row.

## Example profile

```json
{
  "version": 2,
  "institution": "Example University",
  "graduation_year": 2033,
  "degree_level": "bachelor",
  "field_of_study": "Mechanical engineering",
  "interests": ["mechanical engineering", "product design"],
  "skills": ["CAD", "thermodynamics"],
  "experience": "early",
  "remote": "allow",
  "windows": [
    {"start": "2031-01-15", "end": "2031-04-30"},
    {"type": "summer", "start": "2031-06", "end": "2031-08"}
  ],
  "categories": ["internship", "job"],
  "full_time_jobs_only": true,
  "frequency": "weekly",
  "weekday": 1,
  "delivery_time": "08:30",
  "source_groups": ["portal"],
  "ai_mode": "basic"
}
```

This example searches Singapore job boards for internships and confirmed full-time jobs. It sets a Tuesday digest at 08:30 Singapore time. Delivery also requires explicit activation. See [how to add a source directly in Supabase](source-management.md#add-a-source-in-supabase).

## Work choices

Telegram and the Mini App ask you to choose one work option. They ask separately about events, hackathons and scholarships. Events and hackathons start selected. Keep at least one type overall.

| Work choice | Work entries in `categories` | `full_time_jobs_only` |
|---|---|---|
| Internships only | `"internship"` | `false` |
| Full-time jobs only | `"job"` | `true` |
| Both | `"internship", "job"` | `true` |
| Neither | Omit both work entries and include at least one other type | `false` |

With `full_time_jobs_only` set to `true`, the job title, employment type or description must indicate full-time work for the opening. A possible future move to a full-time role is insufficient. Jobs with no clear hours are skipped. Internships can still be full-time or part-time. For example, choosing **Both** and setting `part_time` to `only` lets you look for part-time internships alongside confirmed full-time jobs.

For compatibility, an omitted `full_time_jobs_only` defaults to `false`. Older job searches keep their working hours rules until you choose a new work option. You can [try a different option for one pilot run](getting-started.md#4-preview-and-request-a-digest) before editing the saved profile.

## How events match your interests

You can describe work and events together. For example, “UX internships” can find a user experience workshop. The event search recognises common abbreviations like UX and AI and looks for the subject behind a work preference. Your work choice still controls which vacancies qualify. To follow another topic, add it to your interests, separated by a comma.

The Singapore calendars sometimes supply only a title. The search prioritises likely matches when reading event pages, combines repeated cards for the same link and Singapore date, and checks cancellations and dates before matching. The Smart setting also checks for related ideas. The bot skips empty sections. Add interests specific to events to broaden the search. It only labels a listing as a sample if the learning system actually selected it for review.

## Fields and defaults

Older profiles are normalised in memory. The new settings apply on the next search. Pending listings must match again. Changing matching criteria or mode invalidates an unsent reservation. Sent cards and uncertain deliveries keep their original snapshots.

| Fields | Meaning |
|---|---|
| `university` or `institution`, `graduation_year`, `degree_level`, `field_of_study` | Optional education details. Use a four-digit year. Common degree names include bachelor, master, doctorate and diploma. Stage checks estimate the academic year and flag uncertainty. |
| `job_titles`, `interests`, `industries`, `skills`, `keywords`, `descriptions` | Arrays of phrases. Basic matches any title preference in the title or any other interest in the listing. Longer descriptions also use word overlap. Field of study is a fallback when no topics are supplied. No topics or field means broad relevance. |
| `preferred_employers`, `excluded_employers`, `excluded_keywords` | Arrays of literal phrases. Preferred employers can satisfy relevance. Exclusions and eligibility always take precedence. |
| `countries`, `cities` | Search is restricted to Singapore. Use Work preferences → Eligibility requirements to narrow results by area. A matching word in a company biography cannot override a conflicting workplace. |
| `experience` | `early` (default) screens out senior job titles and explicit experience requirements above two years. Preferred experience, entry-level options and roles without a stated minimum may remain. Choose `any` to include experienced positions too. |
| `remote`, `hybrid`, `relocation` | Remote accepts allow (default), exclude or only. Hybrid defaults to true. Online roles and events need evidence of access from Singapore. Legacy relocation settings cannot expand this scope. |
| `work_authorisation` | Optional list of jurisdictions. An empty list explicitly confirms none. Omit when unknown. Check work rights independently. |
| `windows`, `part_time_windows` | Inclusive start and end in YYYY-MM or YYYY-MM-DD. Optional type is custom, summer, off-cycle, spring, fall, autumn or winter. Empty means unrestricted. Seasonal labels do not imply fixed months. |
| `part_time` | `allow` (default), `exclude` or `only`. With full-time jobs selected, this setting and `part_time_windows` apply to internships. Part-time dates are unrestricted unless `part_time_windows` is set. |
| `categories` | If omitted, defaults to `internship`, `event` and `hackathon`. Also supports `job` and `scholarship`. Careers groups internships, jobs and scholarships. Events includes hackathons. |
| `full_time_jobs_only` | Defaults to `false`. Set to `true` to require full-time evidence for jobs. See [work choices](#work-choices). |
| `require_known` | Optional strict checks for location, schedule, graduation, degree or authorisation. Otherwise ambiguous evidence can surface with a confirmation note. |
| `source_packs`, `custom_sources` | The general Singapore sites apply when packs are omitted. An explicit list replaces them. Add up to 20 public HTTPS indexes. An empty pack list and no custom sites pauses collection. |
| `source_groups` | Defaults to portal, directory, campus, calendar and seasonal. This narrows the selected packs and custom sources by purpose. An empty list disables collection. |
| `timezone`, `frequency`, `weekday`, `delivery_time` | Asia/Singapore by default. Choose daily, weekly or off, Monday 0 through Sunday 6 and local HH:MM (default 07:30). New version 2 profiles and guided setup default to off. Unversioned and version 1 profiles keep the older daily default. Off blocks manual daily delivery too. |
| `ai_mode` | Guided setup selects `smart`, which recognises related ideas. `basic` checks words and runs without a model. `personalised` can also learn from ratings with explicit feedback and training. Advanced settings let you change this later. Omitting the field uses `SEMANTIC_MODE` or Basic. |

Arrays of phrases accept up to 100 entries each, with at most 400 characters per entry. Eligibility and date extraction use English text patterns. Publisher-specific adapters may have narrower coverage. Always review the actual listing.

## Change options in Supabase

Finish the one-time test digest first. In a private installation using `PROFILE_SOURCE=database`, pause collection and open **Supabase → SQL Editor → New query**. Run the [source inspection query](source-management.md#add-a-source-in-supabase) to see the current revision and groups. Use the Mini App if installed or edit the example below.

This example keeps the general Singapore sites, adds the technology group, excludes remote listings and limits internships to part-time positions. Remove any line you don’t want to change and check the commas. Each listed field replaces its previous value, so include every group you want to keep. Replace `1` with the revision you just saw.

```sql
UPDATE opportunity_bot.owner_profile
SET settings = settings || '{
  "source_packs": ["singapore", "technology"],
  "remote": "exclude",
  "part_time": "only"
}'::jsonb
WHERE singleton AND revision = 1 AND settings->>'version' = '2'
  AND settings->>'frequency' = 'off'
RETURNING revision, settings->'source_packs' AS groups,
          settings->>'remote' AS remote, settings->>'part_time' AS part_time;
```

One returned row confirms the change. If no row appeared, check the revision and confirm the saved frequency is off. To restore the guided defaults for these fields, use `["singapore"]`, `"allow"` and `"allow"` with the new revision. [Validate and preview with the regular collector](deployment.md#validate-and-bind-the-owner) before enabling any alerts. For matching mode and time zone, use the Mini App so the runtime settings stay in sync.

## Matching and learning

Eligibility runs first in every mode. A relevant topic cannot override a date conflict, an excluded employer or a work type you did not choose. The next search uses the new profile. Existing sent items keep their original details.

- **Basic** uses word boundaries, selected employer and job title rules, and word overlap for longer descriptions.
- **Smart** adds related ideas. A CPU worker compares interests with the title and selected passages using [MiniLM](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41). The current cutoff of 0.41 measures text similarity. It is not a probability. The worker receives no Telegram or database credentials and scores up to 450 distinct eligible records per run. Installation or inference failure leaves the word matches available.
- **Personalised** starts with Smart. With [feedback and training](deployment.md#optional-feedback-and-learning) enabled, ratings can influence the order and selection of later listings. **Random sample** helps measure missed matches. **Review sample** identifies a borderline case. **Suggested match** indicates a learned recommendation. Missing ratings, bookmarks and applications are not votes.

Each channel trains a separate logistic regression on fixed MiniLM features. Older delivery days train the candidate and later days test it. Ranking starts evaluation at 50 ratings, filtering at 100 and wider threshold tuning at 200. Raise these limits with `RANK_LABELS`, `FILTER_LABELS` and `OPTIMISE_LABELS`. Mixed ratings, enough distinct days and fresh held-out examples are required. A stage must qualify twice before promotion. A regression can revert to the baseline. Choose Smart to stop applying learned preferences without deleting your ratings.

## Changing where preferences live

In either mode, [validate and run setup](deployment.md#validate-and-bind-the-owner) with the same owner and database. The Mini App reads the profile and allows edits only in database mode. The runner uses a single profile snapshot during a run. Stop active jobs before switching modes.

- To switch to database mode, set `PROFILE_SOURCE=database`, repeat setup and enter your preferences through the authenticated app. An existing saved database profile will be reused. The runner never silently imports or overwrites it from a secret.
- To return to environment mode, set your own `MATCH_PROFILE`, change `PROFILE_SOURCE` to `environment` and repeat setup. Any earlier database profile remains stored until removed. Review the source selection and run an unsent preview before resuming delivery.
