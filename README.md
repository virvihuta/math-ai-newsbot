# Math & AI newsbot

Finds new math results and AI news every day and posts them to a private Discord channel:
a digest of the 5 best stories at about 06:15 (Rome time), plus at most 2 breaking-news alerts a day.

Each story comes with:

- **one line** on what happened
- the **primary source** (the paper or the official post, not the coverage)
- **why it matters** to a math and AI audience
- a **reel hook** and a "Here's the crazy part." line, in the reel structure
- **red flags**: preprint, self-reported benchmarks, a famous problem claimed by one author, hype wording, no primary source found, a link that didn't load

Runs free on GitHub Actions. The only cost is the Anthropic API, about $2.50 a month.

## How it works

```
arXiv (all math except math.GM, cs.AI, cs.LG) ─┐
Quanta Magazine ───────────────────────────────┼─► skip already-sent ─► merge duplicates
Hacker News (Algolia API) ─────────────────────┤      (an HN post about today's arXiv paper becomes one story)
r/math (best effort, usually blocked) ─────────┘
        │
        ▼
Claude Haiku 5.5 reads ~1,000 titles and scores the promising ones (1-10)
        │
        ▼
code ranks: score × area weight (analysis, number theory, combinatorics, logic,
linear algebra get ×1.25-1.3) + Hacker News points + Quanta coverage + number of sources
        │
        ▼
find the primary source behind news links ─► rule-based red flags
        │
        ▼
Claude Sonnet 5.5 picks the top 5 and writes them up
(it refers to stories and links by number only, so it can't invent a URL)
        │
        ▼
check every primary link loads ─► Discord
```

If the model is unavailable (no key, API down, credit ran out), the bot still sends a plain
version built from the source text and the rules, and says so at the top.

**Alerts** run every 30 minutes but cost nothing on most runs. Only a story with 250+ points on
Hacker News (or climbing 60+ points an hour), or a new Quanta article, gets scored by the model,
and it must score 8+/10 (Quanta: 9+). No alerts from 23:00 to 07:00; the digest catches those.

## Setup (about 15 minutes)

1. **Create the repo.** Make a new **public** GitHub repository and push this folder to it.
   Public repos get unlimited Actions minutes. The only data the bot commits is
   `state/state.json`, a list of story ids already sent.

2. **Create the Discord webhook.** In your server: *Server Settings → Integrations → Webhooks →
   New Webhook*, pick your private channel, then *Copy Webhook URL*.

3. **Create an Anthropic API key** at [platform.claude.com](https://platform.claude.com) →
   *API keys*. While you're there, set a monthly spend limit (e.g. $5) under *Limits*, so a bug
   can never cost more than that.

4. **Add both as secrets.** In the GitHub repo: *Settings → Secrets and variables → Actions →
   New repository secret*:
   - `ANTHROPIC_API_KEY`
   - `DISCORD_WEBHOOK_URL`

   They never appear in the code or the logs.

5. **Test it.** *Actions → Daily digest → Run workflow*, tick **force**, run. The digest should
   appear in Discord within a couple of minutes. After that it runs by itself.

If the "Save what was sent" step fails with a permission error, go to *Settings → Actions →
General → Workflow permissions* and choose **Read and write permissions**.

## When something breaks

- A crash posts a 🛠️ message to the same Discord channel, and GitHub emails you about the failed run.
- One source failing doesn't stop the digest; the header says which source was unavailable.
- If you never see a digest at all, check the *Actions* tab.

## Run it on your laptop

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m newsbot digest --dry-run --force            # print the digest, send nothing
.venv/bin/python -m newsbot digest --dry-run --force --no-llm   # the free rules-only version
.venv/bin/pytest -q                                              # offline tests
```

For the model version locally, set `ANTHROPIC_API_KEY` in your shell first.
`--dry-run` never posts and never saves state.

## Tuning

Everything lives in [`newsbot/config.py`](newsbot/config.py): area weights, alert thresholds,
quiet hours, how many stories, and the models. The writing rules and hook style are in
[`newsbot/prompts.py`](newsbot/prompts.py).

## Cost

At November 2026 prices, a digest costs about $0.005 for Haiku plus about $0.07 for Sonnet;
alerts cost nearly nothing. Each run prints its token use and an estimated cost in the Actions
log, and the digest header shows the day's cost.

## Known limits (v1)

- **GitHub can start scheduled runs late** when it's busy, sometimes by hours. The digest runs
  twice each morning to cover for this. Alerts can still arrive late; a free Cloudflare
  scheduled trigger fixes this and is the next step.
- **r/math** answers with 404 or 429 to automated readers right now. The bot tries every
  morning and skips it quietly.
- Coming next: lab blogs (Anthropic, OpenAI, Google DeepMind), then Mastodon and Bluesky
  accounts as the free stand-in for X.
