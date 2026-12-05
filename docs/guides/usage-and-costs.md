# AI usage and costs

PlummyKnowledge records every call it makes to an AI provider and shows how many tokens were used and what they
cost ([ADR-031](../adr/0031-ai-usage-and-cost-accounting.md)). Administrators see the whole installation; every
user sees their own usage. Spending limits can notify or stop new requests.

## What is counted

- **Tokens come from the provider's answer**, never from an estimate: input, cached input, cache writes, output,
  reasoning, and the compute time of local models. A provider that reports nothing leaves the call marked
  "tokens unknown"; the statistics show the share of such calls.
- Every call counts: chat answers (also stopped and failed ones, with what the provider reported), the embedding
  of a question for search, document indexing, embedding profile tests and evaluation runs.
- **Estimated cost** = tokens × the price list valid at the time of the call. PlummyKnowledge ships prices for the
  recommended models; models without a price cost nothing in the estimate and appear under "data quality".
  Local models (Ollama) cost 0.
- **Billed cost** is what OpenAI or Anthropic actually charged, read from their billing API (see below). It
  replaces the estimate for days the provider considers closed. Billing covers the whole provider account, so it
  is used only for questions about providers, not about users, assistants or knowledge bases.

Money is in USD with up to 12 decimal places: a single embedding of a question costing $0.00000014 is not lost.

## Who sees what

| Who | Where | What |
|---|---|---|
| Administrator (permission `usage.read`) | `/api/v1/usage/*` | The whole installation: totals, series, top users, assistants, knowledge bases and models, events, CSV export, billed against estimated |
| Anyone signed in | `/api/v1/me/usage/*` | Their own calls only, by assistant and model, and their own limit |
| Holders of `providers.manage` | Price list, billing keys, limits | Change prices, recalculate a period, add billing keys, set limits |

The CSV export (at most 100 000 rows, 5 exports per hour) is recorded in the audit log as `usage.exported`. No
statistics response or export contains prompts, answers or document text.

## Prices

The price list keeps history: changing a price ends the current row and starts a new one, so earlier calls keep
the price that was valid when they happened. To apply a corrected price to the past, recalculate a period
(`POST /api/v1/usage/prices/recalculate`, one at a time; it appears in `/api/v1/jobs?type=usage`).

## Billed costs from the provider

Add an **admin key** on the provider's page (billing section). It is stored encrypted, never shown again, and used
only by the worker, once an hour, to read daily costs:

| Provider | Key | Scope filter |
|---|---|---|
| OpenAI | Organization admin key (`sk-admin-…`) | A project ID, to count only the project PlummyKnowledge uses |
| Anthropic | Admin API key (`sk-ant-admin…`) or a key with `read:analytics` | A workspace ID |

Recommendations:

- **Give PlummyKnowledge its own OpenAI project or Anthropic workspace** and set it as the scope filter. Otherwise
  the billed cost includes every other application on the same account, and billed and estimated will not match.
- An admin key reads the costs of the whole organization at the provider. Keep it separate from the API key used
  for chat; you can remove it at any time (the billed rows already read stay).
- OpenAI closes a day after it ends; Anthropic updates every few hours and may revise the last week. The page shows
  until when billed data is complete.
- The worker reaches `api.openai.com` and `api.anthropic.com` directly. Behind an egress proxy, see
  [DEPLOYMENT.md §7.8](../DEPLOYMENT.md) (network purpose `billing`).

After three failed syncs in a row (for example, a revoked key) the users with `providers.manage` get a
notification and a letter.

## Spending limits

A limit is a monthly amount (calendar month, UTC) for the installation, one provider, one assistant or one user.
It is compared with the **estimated** cost as calls happen; billed data comes too late to stop anything.

- **Soft limit** — notifications only, at its thresholds (50 %, 80 % and 100 % by default). Requests continue
  above 100 %.
- **Hard limit** — at 100 % new chat messages, search by meaning and document indexing are refused with
  `usage_limit_reached` until the next month or until the limit is raised or removed. An answer that is already
  streaming is not cut, so the month can end slightly above the amount. Keyword search, connection tests and
  embedding profile tests keep working. An indexing job stopped by a limit fails without retries: retry it from
  the jobs page after raising the limit.

All limits that cover a request apply: the installation's, its provider's, its assistant's and its user's.

Each threshold notifies once a month, in the app (the bell, `/api/v1/me/notifications`) and by mail when mail is
set up and the limit has "notify by email" on. Recipients are the users with `providers.manage` and, for a user's
own limit, that user. Notifications are kept 90 days.

## Retention

| Data | Kept | Removed by |
|---|---|---|
| Usage events | 400 days (`USAGE_EVENTS_RETENTION_DAYS`) | `maintenance prune-usage` on the host timer, see [Operations](operations.md) |
| Daily sums | 1830 days (`USAGE_ROLLUPS_RETENTION_DAYS`) | The same command |
| Notifications | 90 days | Automatically |

Statistics for periods older than the events' retention still work from the daily sums; the event list and the
CSV export cover only the retained events.
