# Set up your own bot

This setup sends one requested digest to your private Telegram chat. Scheduled alerts stay off. You can also test the Mini App without hosting a website.

**Start each session in GitHub Actions first.** On the workflow page, select **Run workflow → main** and the action named below. Open the running job to see when to send the Telegram command. The bot listens only while a session is running. Use one Telegram account throughout.

## 1. Make a private installation

Keep personal data and credentials in an independent private repository. A fork of a public repository is public.

- **With GitHub Importer** open [Import a repository](https://github.com/new/import), paste the public project's HTTPS clone URL, choose a new name and select **Private**. Check that the default branch is `main`, Actions is enabled and the repository shows a lock.
- **With the GitHub CLI** run the following from a fresh clone of the public repository on `main`. Choose an unused repository name. Use `personal` for future pushes to your installation.

```sh
gh repo create my-radar --private --source=. --remote=personal --push
```

Only give write access to people you trust with your credentials. Review changes before bringing them into a private deployment.

## 2. Connect Telegram and Supabase

Create a dedicated bot with `/newbot` in [BotFather](https://t.me/BotFather). Create a [new Supabase project](https://supabase.com/dashboard/new). Under **Connect**, select **Session pooler** on port **5432**. Keep the `opportunity_bot` schema out of exposed API schemas. The installer refuses an existing application database.

In your private GitHub repository, open **Settings → Secrets and variables → Actions → Secrets → New repository secret**. Add these six secrets once.

| Name | What to enter |
|---|---|
| `PILOT_BOT_USERNAME` | Your new bot username, including the `bot` suffix |
| `PILOT_TELEGRAM_BOT_TOKEN` | BotFather’s token |
| `PILOT_PROJECT_REF` | The 20 characters after `postgres.` in the pooler username |
| `PILOT_POOLER_HOST` | Just the hostname, such as `aws-0-ap-southeast-1.pooler.supabase.com` |
| `PILOT_DB_PASSWORD` | The raw project database password, without URL encoding |
| `PILOT_CHAT_CODE` | A new random 32-character code of letters and digits from your password manager |

Keep all six out of source files, screenshots, workflow forms and public issues. The temporary chat code is the only secret to send to the bot.

## 3. Verify and install

1. Open the bot's private chat, press **Start** and send `/start YOUR_CODE` with the temporary code. No reply is expected. Keep other bot listeners and webhooks off.
2. Run **Private pilot setup → verify** within 24 hours. This checks the bot, private sender and empty project without writing to them. Resolve any error before proceeding.
3. Run **Private pilot setup → install** once. It creates the tables, binds them to your verified account and opens a setup session.
4. Wait for **Listening for /setup** and send `/setup`. Choose internships, full-time jobs, both or neither. Choose events, hackathons and scholarships separately. Describe your interests, including topics for events. Education and availability are optional. Singapore time and Smart matching are selected for you.
5. Tap **Save profile**. Once the job confirms the save, remove `PILOT_CHAT_CODE` from GitHub. You can delete the challenge message from Telegram. Keep the other five secrets for later sessions.

## 4. Preview and request a digest

1. Run **Preview a saved profile → baseline**. Keep **Work scope** at **saved** and leave the encryption field blank. Check **Unsent matches** and **Categories** in the completed job. The runner discards the temporary results.
2. Run **Send one private test digest → send**. Keep **Work scope** at **saved**. **To test the Mini App, tick “Keep the confirmed cards in Supabase” now.** Otherwise this test saves no history.
3. Wait for **Waiting for /digest**. Send `/digest` once in the same chat within 20 minutes. The bot can also accept a pending command under an hour old. A newer `/cancel` or `/stop` cancels it before the final check.
4. Check Telegram. The bot sends one message of complete cards with safe links. If none qualify, it sends nothing. Check the chat before retrying an uncertain delivery.

**After saving a receipt**, only cards confirmed by Telegram enter your history. This ends the empty pilot phase. The first preview, test digest and profile reset require an unused installation. Use the [regular collector](deployment.md#preview-and-activate) for future previews or deliveries. Finish the first test before [adding sites](source-management.md#add-a-source-in-supabase) or [editing advanced options](configuration.md#change-options-in-supabase).

<details>
<summary>Other preview options and missing results</summary>

- The test digest and **baseline** search INTERNSG, Wellfound Singapore, Luma Singapore and Meetup Singapore. **preview** uses saved built-in sources. **Work scope** changes only the work types for this run.
- For missing events, **calendar** checks the selected event types without topic matching. **Candidates** counts eligible entries. **Events** breaks down descriptions, word matches and semantic scoring. **Sent counts** requires a confirmed delivery.
- To see matches privately, enter a public [age](https://github.com/FiloSottile/age) recipient in `age_recipient`. Download the one-day artifact and decrypt `preview.json.age` locally. Keep the private key and report outside Git.

</details>

## 5. Try the Mini App

Use this after keeping a confirmed receipt. A GitHub runner hosts the interface through a temporary Cloudflare Quick Tunnel. The address is public and changes each session. Only the verified Telegram owner can load private data. Allow up to 85 runner minutes including waiting.

1. Run **Test the private Telegram Mini App → start**. When **Wait for /app** starts, send `/app` once within 20 minutes. Tap **Open OpportunityRadar** inside Telegram. Keep the button private. It works for up to an hour.
2. Bookmark a card and look under **Saved**. Tap **Interested** or **Pass** to rate it. Tap the same rating again to clear it.
3. Tap a title and choose **Application status → Applied**. Look under **Tracker**. Choose **Not tracked** to undo. This never submits an application.
4. In **Settings**, change an interest, leave notifications **Off** and tap **Save changes**. Close and reopen the app from the same button to check. The trial blocks notification activation, data deletion and learning resets. It stores ratings with automatic training off.
5. To check Supabase independently, run the same workflow with **history**. This reads the current settings revision and each delivered card's saved flag, rating and tracking status. The first profile save is revision 1. Each update advances it. `replay=matched` means the recorded actions explain the saved state. `partial` means a complete replay was unavailable, for example after retry records expire. Delete the private run when you finish reviewing it.

When hosting ends, your data stays in Supabase. Start a new session and send a new `/app` to return. Ignore old buttons. See [ongoing hosting](deployment.md#optional-mini-app) for an always-available menu button.

## Edit or pause

Run **Set up through Telegram → edit**. Wait for **Listening for /settings**, then send `/settings`. Adjust work, other opportunities, interests or notification frequency. Choose **Off (pause)** to pause. Tap **Save changes** or send `/cancel` to discard. With a feedback webhook installed, use the [Mini App](deployment.md#optional-mini-app) instead.

Choosing Daily or Weekly alone cannot start regular delivery. Follow the [deployment guide](deployment.md) when ready.

## If the bot goes quiet

| Situation | Next step |
|---|---|
| Job is still listening | Send the matching command in the verified private chat. Repeat `/setup` or `/settings` to reopen the current question. Use the newest buttons. |
| Tables exist, but setup expired or failed | Run **Set up through Telegram → start** and send `/setup` again. For edits choose **edit**. Start a fresh run. Drafts expire with the one-hour session. Avoid reinstalling. |
| Job confirmed a save but the last reply is missing | The save succeeded. Continue to the next step. |
| You want to erase an unused profile | Before any receipt, custom sites or operational data, run **Set up through Telegram → reset-profile** with `RESET PROFILE` on a paused installation. Then run **start**. This keeps the owner binding, tables and chat. |
