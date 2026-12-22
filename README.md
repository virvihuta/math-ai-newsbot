# Math & AI newsbot

Finds new math results and AI news every day and shows them on a small website you can add to
your phone's home screen: a digest of the 5 best stories at about 06:15 (Rome time), plus at most
2 breaking-news alerts a day.

Each story comes with:

- **one line** on what happened
- the **primary source** (the paper or the official post, not the coverage)
- **why it matters** to a math and AI audience
- a **reel hook** and a "Here's the crazy part." line, in the reel structure
- **red flags**: preprint, self-reported benchmarks, a famous problem claimed by one author, hype wording, no primary source found, a link that didn't load
- a **Copy hook** button

The page shows alerts at the top, then today's top 5, then past days.

Runs free on GitHub Actions and GitHub Pages. The only cost is the Anthropic API, about $2.50 a month.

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
check every primary link loads
        │
        ▼
save to data/days/<date>.json ─► commit ─► redeploy the site on GitHub Pages
```

If the model is unavailable (no key, API down, credit ran out), the bot still saves a plain
version built from the source text and the rules, and the page says so above the stories.

**Alerts** run every 30 minutes but cost nothing on most runs. Only a story with 250+ points on
Hacker News (or climbing 60+ points an hour), or a new Quanta article, gets scored by the model,
and it must score 8+/10 (Quanta: 9+). No alerts from 23:00 to 07:00; the digest catches those.

## Setup (about 10 minutes)

The repo must stay **public**: that gives unlimited Actions minutes and free GitHub Pages.
It also means the site and everything in `data/` are public. They hold only the stories and
hooks, never the API key.

1. **Turn on GitHub Pages.** In the repo: *Settings → Pages → Build and deployment → Source*,
   choose **GitHub Actions**. Nothing else to fill in.

2. **Create an Anthropic API key** at [platform.claude.com](https://platform.claude.com) →
   *API keys*. While you're there, set a monthly spend limit (e.g. $5) under *Limits*, so a bug
   can never cost more than that.

3. **Add it as the one secret.** *Settings → Secrets and variables → Actions → New repository
   secret*, name `ANTHROPIC_API_KEY`. It never appears in the code, the logs or the site.

4. **Run it once.** *Actions → Daily digest → Run workflow*, tick **force**, run. After 2–3
   minutes the *website* job shows the link to your site:
   `https://<your-username>.github.io/math-ai-newsbot/`. After that it runs by itself.

5. **Put it on your phone.** Open the link in Safari (iPhone) or Chrome (Android), then
   *Share → Add to Home Screen* (Chrome: *⋮ → Add to Home screen*). It opens full screen
   like an app, refreshes when you come back to it, and shows the last digest it loaded when
   you're offline.

If the "Save the results" step fails with a permission error, go to *Settings → Actions →
General → Workflow permissions* and choose **Read and write permissions**.

## Where the results are

- `data/days/2026-12-22.json`: everything from one day (Rome time): the digest and any alerts.
  A forced re-run on the same day is added, not overwritten. Kept forever; about 20 KB a day.
- `data/index.json`: the list of days, for the page.
- `data/status.json`: the last crash of each workflow, if any; the next good run clears it.
- `state/state.json`: story ids already shown, so nothing repeats (pruned after 21 days).

The workflows commit these, then redeploy the site. An alerts check that finds nothing
commits and deploys nothing. The page code lives in [`site/`](site/); a change there
redeploys by itself through the *Website* workflow.

## When something breaks

- A crash shows as a red banner at the top of the site, and GitHub emails you about the failed run.
- One source failing doesn't stop the digest; the line under "Today's top 5" says which source
  was unavailable.
- If the site doesn't update, check the *Actions* tab.

## Run it on your laptop

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m newsbot digest --dry-run --force            # print the digest, save nothing
.venv/bin/python -m newsbot digest --dry-run --force --no-llm   # the free rules-only version
.venv/bin/pytest -q                                              # offline tests
```

For the model version locally, set `ANTHROPIC_API_KEY` in your shell first.
`--dry-run` never writes to `data/` or `state/`.

To look at the site locally, build it the way the workflow does and serve it:

```bash
rm -rf _site && mkdir _site && cp -R site/. _site/ && cp -R data _site/data
python3 -m http.server -d _site 8000    # then open http://localhost:8000
```

## Tuning

Everything lives in [`newsbot/config.py`](newsbot/config.py): area weights, alert thresholds,
quiet hours, how many stories, and the models. The writing rules and hook style are in
[`newsbot/prompts.py`](newsbot/prompts.py).

## Cost

At November 2026 prices, a digest costs about $0.005 for Haiku plus about $0.07 for Sonnet;
alerts cost nearly nothing. Each run prints its token use and an estimated cost in the Actions
log, and the site shows each digest's cost under its heading.

## Known limits (v1)

- **GitHub can start scheduled runs late or skip them** when it's busy, sometimes by hours.
  The digest gets eight tries each morning (every 30 minutes from 06:17 Rome time) and runs
  on the first one that starts, so it usually still arrives early. The time at the top of the
  page shows when it last changed. Alerts can still arrive late or be missed; fixing that
  needs an outside scheduler, which would mean another account.
- **r/math** answers with 404 or 429 to automated readers right now. The bot tries every
  morning and skips it quietly.
- Coming next: lab blogs (Anthropic, OpenAI, Google DeepMind), then Mastodon and Bluesky
  accounts as the free stand-in for X.
