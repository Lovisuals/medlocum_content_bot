# Frontdesk Community
A private operations desk for one Telegram community operator, with its own bot identity, destination allowlist and PostgreSQL database.

Use the [installation guide](INSTALL.md) to provision one stack per customer. See [the offer](sales/offer.md), [demo](sales/demo-60s.md) and [onboarding checklist](sales/onboarding-checklist.md).

## What is implemented
- Member welcome, rules, exact-match approved FAQs and round-robin support contacts.
- Private owner and delegated administrator menus; manual staff requests or single-use, 10-minute admin invites.
- Native Telegram join-request queue distinct from staff access. Decisions are scoped to the configured destinations; unknown effects are not retried.
- Text content library; pending, delivered, cancelled and uncertain job states; daily/weekly local-clock recurrence, persisted in Postgres.
- Optional private sponsorship intake and receipt review. A human checks actual funds. Approval creates a draft; scheduling is a separate action. No payment processor, automatic settlement, automatic fulfilment or prediction of revenue.
- Opt-in literal term moderation, operational audit history and private operator-side backups.

This is a clean implementation; it is not a dump or migration of an existing customer installation. No chat imports, bot token migration, live hosting or user deliveries are required for tests.

Brand accent is configuration metadata for future web surfaces. Telegram controls its own native colours. The configured desk name is used inside messages and does not rename the registered BotFather username. The kit uses administrator-managed text announcements; it does not claim a media editor, click tracking, AI answering or self-service SaaS billing.

## Operator examples
In a private DM to your new bot: `/admin`, `/new Friday workshop starts at noon`, then `/schedule POST_ID GROUP_ID 2027-01-08 12:00 once`. Times are in your configured timezone. The bridge between a receipt and an actual payment is a human proof check; no receipt is ever republished with an ad.

The queue claims before delivery and records uncertain provider outcomes for manual reconciliation. It intentionally favours avoiding duplicates over automatic retries. Confirm or re-schedule only after checking the destination. Telegram requires the bot to have native invite approval rights. In groups, free-text FAQ and moderation need the appropriate message visibility. The kit doesn't create or change group invite links automatically.

## Testing
`python -m pip install -r requirements.txt pytest`, then `python -m pytest -q`. Supply `TEST_DATABASE_URL` targeting an isolated PostgreSQL database for integration cases (the suite creates disposable schemas). The clean Compose verification is `./setup.sh --smoke`. Live Telegram identity and delivery must be tested separately in a consenting client's private test group.

