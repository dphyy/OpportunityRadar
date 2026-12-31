# OpportunityRadar

Find Singapore internships, full-time jobs, events, hackathons and scholarships in a private Telegram chat. Choose what you want to do, which dates work and how often to hear from the bot. The optional Mini App keeps your shortlist, ratings and application status together.

**Self-hosted beta · One owner per installation · MIT**

[Set up your own bot](docs/getting-started.md) · [Customise matching](docs/configuration.md) · [Manage sources](docs/source-management.md) · [Run regular alerts](docs/deployment.md)

<p>
  <img width="23%" src="docs/screenshots/onboarding.png" alt="Choose work and other opportunities">
  <img width="23%" src="docs/screenshots/feed.png" alt="Review Singapore listings">
  <img width="23%" src="docs/screenshots/settings.png" alt="Manage your preferences">
  <img width="23%" src="docs/screenshots/learning.png" alt="Choose how matching works">
</p>

*The demo and screenshots use fictional profiles and listings.*

## Try it without an account

From a checkout with Node.js 22, run

```sh
node scripts/demo.mjs
```

Open the local address printed in the terminal. Save a listing, rate it and change its status to **Interview**. Open **Tracker** to see the change. Choose **Setup** to try onboarding. Refresh to reset the demo.

## How the search works

1. **Tell the bot what you want.** Pick internships, full-time jobs, both or neither. Select events, hackathons and scholarships separately. You can skip education details and dates.
2. **Search Singapore.** The four starting sites are INTERNSG, Wellfound Singapore, Luma Singapore and Meetup Singapore. Add public indexes or optional university and industry sources later. The starting sites have limited scholarship and hackathon coverage.
3. **Match and review.** Eligibility and exclusions apply before ranking. Basic uses words and rules. Smart also compares meaning using MiniLM on the runner. Personalised can learn from explicit ratings after you enable feedback and training.
4. **Act on a match.** Open **Apply** or **Register / details** in Telegram. Check uncertain dates with the publisher. In the Mini App you can save matches and track applications. The bot never submits applications.

## Install privately

Use an independent **private** GitHub repository, a dedicated Telegram bot and a new Supabase project. Follow the [setup guide](docs/getting-started.md) to run `/setup`, preview your matches and request `/digest`. Tick **Keep the confirmed cards in Supabase** before requesting the digest to [try the Mini App](docs/getting-started.md#5-try-the-mini-app) with `/app`. Each command requires its matching GitHub Actions session.

Regular collection, delivery, learning and private report uploads start off. The [deployment guide](docs/deployment.md) covers activation, hosting costs, the Mini App and feedback. The public repository runs synthetic checks. Installation workflows require a private copy.

Coverage varies. Publishers can restrict access, change their layouts or omit details. Empty sections are normal when nothing qualifies. Review site terms and verify the original listing before applying.

[Security and privacy](.github/SECURITY.md) · [Contributing and tests](.github/CONTRIBUTING.md) · [MIT licence](LICENSE)

The licence covers the project code and documentation. Publisher content, third-party software and the separately downloaded [MiniLM model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) retain their own terms.
