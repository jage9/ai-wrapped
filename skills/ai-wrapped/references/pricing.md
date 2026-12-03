# Pricing: what the year's tokens would cost at API prices

The `api_cost` card answers one question: if every request this person's agents made had gone through the providers'
own APIs at list price, what would the bill be? Scripts compute it (`SKILL/scripts/pricing.py`, called by `aggregate.py`);
you never do the arithmetic. Read this when the summary shows an "API bill gaps" line, when the user asks how the
number was worked out, or when you add prices for a model.

## Contents
- What the number is (and isn't)
- From first principles: one request at a time
- Provider rules that change the answer
- Model ids → prices
- Accuracy ladder
- Growing the price table
- Caveats to keep in mind

## What the number is (and isn't)

- **Is:** official, non-subsidized, first-party list prices (standard tier) applied to every token the logs record
  for the year, as of `cost.as_of`. The table and its source URLs live in `assets/prices.json`.
- **Isn't:** what the user paid. Subscriptions (Claude Max, ChatGPT Pro…) bundle usage for a flat fee; that gap is
  the joke. Copy never says "you spent". OpenCode's `cost_usd` is the one place real spend shows up; it stays a
  separate fact.
- **A floor.** Anything that can't be priced adds $0 and makes `cost.at_least` true. The number can grow as gaps
  close, never shrink because a guess was wrong in the user's favour.

## From first principles: one request at a time

Every agent turn is one or more API requests. Each request's bill is

```
uncached input × input price
+ 5-minute cache writes × cache-write price (Anthropic: 1.25 × input)
+ 1-hour cache writes   × 1-hour price      (Anthropic: 2 × input)
+ cache reads           × cache-read price  (≈ 0.05–0.1 × input)
+ output (reasoning included) × output price
+ server web searches × $10 / 1,000 (Anthropic)
```

Collectors store exactly that split per day and model (`usage` rows: `[input, output, cache_read, cache_write,
cache_write_1h, web_searches]`), so the year's bill is the sum over every (day, model, tier) bucket. Agents re-send
the whole conversation on every turn, which is why cache reads dominate: often 90%+ of tokens. Pricing them at the
full input rate would overstate the bill 5–10×; that counterfactual is `cost.without_cache`, and
`cost.cache_saved` is the difference (the card's usual punchline).

Avoiding double counts, per source:
- **Claude Code**: `input_tokens` already excludes cache tokens. One assistant message is logged once per content
  block, so usage is de-duplicated by message id (sub-agent transcripts included, also de-duplicated).
- **Codex**: `input_tokens` *includes* `cached_input_tokens`; `output_tokens` *includes* reasoning. Usage comes from
  per-response records (or per-turn deltas), never from the running total. A thread whose only record is a DB total
  has no split and is never priced (`cost.unsplit_tokens`).
- **Gemini CLI**: `input` includes `cached`; `thoughts` are billed as output.
- **Tools with no token logs** (Cursor, Antigravity, most chat apps) can't be priced at all: `cost.not_counted`.

## Provider rules that change the answer

- **Long context** is priced per request by its whole prompt (input + cache reads + cache writes): OpenAI models
  over 272K tokens, Gemini 3.1 Pro over 200K, Claude Haiku 5.5 over 100K pay higher rates for that whole request.
  Collectors tag buckets `|>272k`, `|>200k`, `|>100k`; current Opus, Sonnet and Fable models have no long-context
  premium.
- **Fast mode** (Claude `speed: fast`, OpenAI's former Priority, now Fast) replaces input and output prices; cache
  prices scale with the new input price. Tagged `|fast`.
- **Not in local logs, so not applied:** batch discounts (50%), data-residency uplifts (Claude `inference_geo`
  1.1×), regional endpoints, volume discounts. The card is "standard tier, global".
- **Free and local models** (`ollama/…`, `lmstudio/…`, ids with a `free` segment) price at $0 and count as priced.

## Model ids → prices

`pricing.py` normalises ids (drops `anthropic/`, `models/`, Bedrock prefixes, `-20251001` dates, `[1m]` tags, Claude
`4.5` → `4-5`), then:
1. **exact** match in the table;
2. **family**: the longest table id that the model id extends with a variant word (`gpt-5.1-codex` → `gpt-5.1`,
   `…-preview-customtools` → `…-preview`). A different version number (`claude-opus-4-9`, `gpt-5.6-codex` vs
   `gpt-5`) or a size word (`mini`, `nano`, `lite`, `flash`, `pro`, `spark`) never falls back: those are other prices.
3. **tool default** for `?` (a turn the log didn't label): the tool's most-used priced model;
4. **local**: a price the agent added to `WORK/prices.local.json` (below); **alias**: a model with no public price
   priced as a named sibling;
5. otherwise **unpriced**, listed in `cost.unpriced_models` with its tokens.

`family`, `tool default` and `alias` are estimates (`cost.estimated_share`).

## Accuracy ladder

From most to least certain, the summary line tells you where this person sits:
1. exact model, split usage, official price: this is most tokens for Claude Code and Codex;
2. family or tool-default match: right family, price may differ slightly;
3. alias: no public price exists; a stand-in the user agreed to;
4. unpriced or no token logs: $0, so the total is "at least".

The card can run at $100+ when 60% of tokens are priced. Below 98% priced, or with any `not_counted` tool, the copy says
"at least". Above about 10% estimated, say "about" (the default kicker already does).

## Growing the price table

When `summary.md` has an "API bill gaps" line with unpriced models holding more than ~1% of tokens, add one line to
the review question: "N models have no price in my table (largest: X). Want me to look up their official API
prices?" Looking up needs the network; only with a yes:

1. Find the model on its provider's **official** pricing page (the domains in `assets/prices.json` → `sources`, or
   the provider's own docs). Never a reseller, router or blog.
2. Write `WORK/prices.local.json` (local only, never shipped):
   ```json
   {"models": {"some-model-id": {"input": 1.25, "output": 10, "cache_read": 0.125,
     "source": "https://<provider>/pricing", "checked": "2026-12-03"}}}
   ```
   Prices are $ per 1M tokens; add `cache_write_5m`, `cache_write_1h`, `long` (`{"over": 272000, ...}`) or `fast`
   when the page lists them. If the provider publishes no price (an internal id such as a review or routing
   model), propose a stand-in and say so: `{"alias": "<table id>", "source": "no public price; ..."}`.
3. Rerun `python3 SKILL/scripts/aggregate.py --work WORK` and read the new API bill line.

Don't edit `assets/prices.json` in place for one user; it is the dated, shared table. If you notice it is stale (a
provider changed list prices), mention it in the delivery note.

## Caveats to keep in mind

- **Today's prices for the whole year.** A model that got cheaper mid-year is priced at today's rate; `cost.as_of`
  is printed in fine print if you want it on the card.
- **Retention.** Claude Code deletes transcripts after 30 days unless `cleanupPeriodDays` was raised, so the bill
  covers what's on disk. Desktop backfill restores prompt counts, not tokens.
- **Several machines.** Rows copied from other machines (`rows/claude-laptop.json`) are merged and priced too.
- **Rounding.** `cost.total_round` is what the card prints ($4,320, $88,240, $313,000); copy may round further ("about
  $4K"); `check.py` accepts rounding to two significant figures.
