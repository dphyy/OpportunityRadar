# Security and privacy

Report a vulnerability privately through GitHub’s **Security → Report a vulnerability** when enabled, or contact a maintainer privately. Supply a revision, impact and synthetic reproduction. Keep real credentials, signed Telegram data, chat IDs and reports out of issues and screenshots.

## Operator checklist

- Run one owner per **private** installation. Treat write access to workflows as access to their secrets. Require two-factor authentication, review collaborators and restrict Actions permissions to what each job needs.
- Use a dedicated bot and database. Keep `opportunity_bot` outside Supabase’s exposed API schemas. Use verified TLS. The first installation binds a hash of the private chat ID. Protect that hash as personal data. Setup rejects a different owner.
- The [setup](../docs/getting-started.md) sessions read Telegram updates temporarily. Only the verified private owner can save. Setup replies and explicitly requested one-time digests are separate from regular alert delivery. Use the same owner across the collector and any [optional services](../docs/deployment.md).
- Use HTTPS and an exact origin for the Mini App. Its API validates Telegram signatures, owner and launch age. Feedback checks the webhook secret, sender, message and rating token. Set `DELIVERY_ENABLED` separately for the runner and Edge Functions. Keep `BOT_ENABLED` off until ready.
- Review each publisher’s permissions and destination. Restrict outbound requests to public addresses and block infrastructure endpoints at the network layer. Application checks alone cannot control changing DNS records. Publishers see requests for their pages. The collector keeps search phrases on the runner.

## Data and deletion

The private database can hold your profile, sources, opportunities, delivery receipts, tracking, ratings and trained models. One-time previews and test scans use a disposable database. Opting into a Mini App receipt saves the confirmed cards to Supabase. The [temporary trial](../docs/getting-started.md#5-try-the-mini-app) uses Cloudflare as its HTTPS proxy and requires signed Telegram owner data. Treat the session button and launch data as private. Telegram retains chat messages independently. GitHub retains workflow inputs, logs, caches and uploaded artifacts separately. Even counts, URLs and encrypted selections may reveal activity.

Regular maintenance expires semantic scores after 45 days and Mini App retry records after two days. Training maintenance removes ratings on deliveries older than 365 days, callback IDs older than 30 days and unused models older than 180 days. Pausing those jobs can delay cleanup.

Use the authenticated Mini App privacy controls or a trusted terminal with the correct owner’s private settings. Pause schedules and sends and let active runs finish first.

| Command | Effect |
|---|---|
| `python -m oppbot export --output run-output` | Writes a readable `private-export.json`. Keep it outside Git. It cannot restore the database. |
| `python -m oppbot reset-learning --confirm reset-learning` | Deletes ratings, learned parameters and evaluation history. Keeps delivery and tracking. |
| `python -m oppbot delete-data --confirm delete-data` | Permanently removes profile and application data including receipts. Old items could appear again. Ownership and deployment controls remain. |

For an uncertain regular delivery, check Telegram against the stored date, channel and snapshot before retrying. A receipt in `review` can mean Telegram accepted the message before a connection failed. Never delete receipts to force a resend.

## Retire a pilot or prepare a public source release

1. Stop jobs and polling. Disable delivery, schedules and any active webhook or hosted service. Never change the visibility of a working deployment.
2. Revoke the retired bot token through BotFather. Reset the dedicated database password and replace any exposed keys or webhook secrets at their providers. Remove unused projects and backups only after confirming what to retain.
3. Remove deployment secrets and variables from GitHub Actions, environments and Dependabot. Inspect repository access, deploy keys, webhooks, release attachments and any Pages deployment. Deleting a GitHub secret does not invalidate the credential it contained.
4. Delete private workflow runs, including any Mini App history checks, and their artifacts. Inspect remaining logs and caches. Review issues, pull requests, screenshots, all remote branches, tags, history and author metadata.
5. If a credential ever entered Git, revoke it immediately. Review provider activity and follow [GitHub’s sensitive data removal guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository) before publication. Deletion cannot recall copies already downloaded.

For a read-only check, sign in to GitHub CLI with access to the repository settings. From a fresh full clone, run the following with the correct owner and repository.

```sh
python -m scripts.check_secrets --history --github OWNER/REPO
```

The command scans tracked filenames, contents and reachable history for common signs of private data. It also prints counts for repository Actions secrets, variables, deployment environments, artifacts and the six pilot workflows. Any positive count or **UNVERIFIED** needs review. A missing permission never counts as zero. Check other logs, repository permissions, external providers and integrations separately.

Only publish reviewed source code. Keep private deployment history and user data out of the distribution.
