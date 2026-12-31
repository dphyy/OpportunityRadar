# Regular alerts and optional integrations

Complete [first setup](getting-started.md) and check your preview. The rest is optional. Keep your installation private. The collector and Mini App must use the same dedicated database, bot and owner.

## Install the collector

Copy [opportunities.yml.example](workflows/opportunities.yml.example) into `.github/workflows/opportunities.yml` on `main` in your **private installation**. To enable ratings and training later, also copy [learning.yml.example](workflows/learning.yml.example) as `.github/workflows/learning.yml`. GitHub’s file editor works. When working locally, push to your private remote.

Keep these additional values in **Settings → Secrets and variables → Actions → Secrets**. The regular workflows use different names from the temporary pilot.

| Secret | Where to get it |
|---|---|
| `DATABASE_URL` | The Supabase Session pooler URI on port 5432 with the password URL-encoded. Use TLS with at least `?sslmode=require` and verify the certificate where supported. Avoid transaction pooling because collection uses session locks. |
| `TELEGRAM_BOT_TOKEN` | The same owner bot token used during setup |
| `TELEGRAM_CHAT_ID` | Run `python3 -m scripts.telegram_admin chat-id` locally. Enter the bot username and token, then send the displayed command to that bot. Do this before installing a webhook. Keep the resulting positive ID private. |
| `MATCH_PROFILE` | Only for environment mode. Use the [JSON example](configuration.md#example-profile) with your own settings. |

In the **Variables** tab, set `PROFILE_SOURCE=database` to reuse your Telegram profile. Leave `MATCH_PROFILE` unset in this mode. The alternative `PROFILE_SOURCE=environment` reads the private JSON secret. It defaults to environment mode. Keep `BOT_ENABLED`, `DELIVERY_ENABLED`, `PRIVATE_ARTIFACTS` and `FEEDBACK_ENABLED` false.

## Validate and bind the owner

Under **Actions → OpportunityRadar → Run workflow**, run **validate** and then **setup**. Validation checks configuration offline. Setup connects to PostgreSQL, applies repeatable schema changes and verifies the hashed chat identity. Repeat **setup** after an upgrade with delivery paused. Stop if the owner differs. Never overwrite that binding to get past a mismatch.

**Local alternative.** Use Python 3.13, PostgreSQL 15+ and the same settings from a trusted environment. Keep credentials out of shell history. Set both switches to false before setup.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m oppbot validate
python -m oppbot setup
python -m oppbot report
```

For Smart or Personalised, install `requirements-semantic.txt` and run `python -m oppbot.embeddings install`. The installer checks the pinned tokenizer and model files. A local scheduler can run `python -m oppbot daily --scheduled` at your chosen time and `python -m oppbot discover` weekly. Enforce `BOT_ENABLED` in your own scheduler. Use only one scheduler per installation.

## Preview and activate

1. Run **report** to check the selected sources. **pilot** checks a small sample and **preview** scans more sources. Both contact publishers without delivering. Setup and registry changes can persist. Preview results roll back.
2. Review coverage and eligibility. To download listings temporarily set `PRIVATE_ARTIFACTS=true`, run a manual preview, download the one-day report and turn uploads back off. Readers of your repository could see the report.
3. Select **Daily** or **Weekly** with [Telegram settings](getting-started.md#edit-or-pause), the Mini App’s **Settings → Notifications** or your environment profile. Telegram changes the frequency and preserves the saved time and weekday. The default is 07:30 Singapore time and Monday for weekly delivery. Use the Mini App for other times in database mode or edit `MATCH_PROFILE` in environment mode. A frequency of **Off** blocks regular manual sends too.
4. When ready, set `DELIVERY_ENABLED=true` and validate again. A manual **daily** can send immediately, outside your chosen time. Set `BOT_ENABLED=true` only for automatic runs. Each local day allows one careers digest and one events digest when there are matches.
5. Check the first arrival. If sending is uncertain, inspect the receipt before retrying. Long lists may arrive as a PDF. Applications still happen on the original site.

**Cost and timing.** The template checks every half hour, up to 1,440 starts per 30 days plus Sunday discovery and optional training. Even skipped or short jobs can use runner time. Scheduled delivery checks the local weekday and earliest delivery time. Avoid times near midnight. GitHub can delay or drop scheduled runs. Monitor Actions minutes, database storage and function usage. Free tiers have limits.

**Pause** by setting `DELIVERY_ENABLED=false` on the runner and in Edge Functions, then `BOT_ENABLED=false`. Check active jobs and stop any local scheduler. Changing a switch cannot recall a process that already read it. Remove installed schedules when retiring the service.

## Optional Mini App

The Mini App adds mobile settings, saved listings, ratings and application tracking. The static site is public. The backend requires signed Telegram launch data from the bound private owner.

1. Choose a dedicated HTTPS origin. In **Supabase → Edge Functions → Secrets** set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and `MINI_APP_ORIGIN` (for example `https://example.pages.dev` with no trailing slash). The function uses the built-in `SUPABASE_DB_URL`.
2. With the [Supabase CLI](https://supabase.com/docs/guides/functions/deploy), select the same project. Deploy the function, which authenticates [Telegram launch data](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app) itself. Build the static site with Node 22 using your public project reference.

```sh
supabase login
supabase link
supabase functions deploy miniapp --no-verify-jwt
MINI_API_URL=https://PROJECT_REF.supabase.co/functions/v1/miniapp node miniapp/build.mjs
```

3. Deploy **only** the contents of `miniapp/dist`, including `_headers`, to an HTTPS host such as [Cloudflare Pages](https://developers.cloudflare.com/pages/get-started/direct-upload/). Confirm the exact origin matches. Never put tokens or database credentials in the build.
4. In BotFather, choose **My Bots → Bot Settings → Menu Button** and set the site URL. Set the GitHub variable `MINI_APP_URL` to the same HTTPS origin. Optional `MINI_APP_SUMMARY=true` enables short summaries with attachments.
5. Open from Telegram. Verify settings. After a regular delivery or a [pilot receipt](getting-started.md#5-try-the-mini-app), try a bookmark and a tracker change. Reopen the app when the one-hour session expires. A direct browser visit cannot load your profile. Reopen a stale form if another session saved changes.

## Optional feedback and learning

Finish chat-based editing first. A webhook and a Telegram polling session cannot share the same bot. Use the Mini App for editing once the webhook is active.

1. Install the learning template above. Run **Private weekly learning → dry-run** to check the webhook and CPU model. Stop if another service uses the bot.
2. In Edge Function secrets, set the same bot token and chat ID plus `FEEDBACK_SECRET`, a fresh random 32–128 character string of letters and digits. Run `supabase functions deploy feedback --no-verify-jwt`. The handler verifies the secret header, private sender, delivery and rating token.
3. In a trusted Python environment with project dependencies, run `python -m scripts.telegram_admin register-feedback`. Enter the same username and token, project reference and feedback secret. The helper verifies the bot and refuses to overwrite another webhook. Repeat the dry run to verify registration.
4. Choose **Personalised** in the Mini App or set `"ai_mode": "personalised"` in an environment profile. Then set `FEEDBACK_ENABLED=true` on the runner and enable `DELIVERY_ENABLED` separately in Supabase for callbacks. At the next normal digest, try **Interested**, **Not interested** and **Clear**. Saving and tracking do not count as ratings.
5. Enabled training runs on Sundays at 07:15 UTC. Review per-channel decisions in the private job summary. The learning workflow offers manual event and internship rollback. Disable feedback to stop new rating controls and training. Disable Edge Function delivery to stop old buttons from updating Telegram.

See [matching and model safeguards](configuration.md#matching-and-learning) and [privacy and recovery](../.github/SECURITY.md).
