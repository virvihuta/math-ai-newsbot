"""All the knobs in one place. Change these, not the code."""

TIMEZONE = "Europe/Rome"

# --- Daily digest -----------------------------------------------------------
DIGEST_STORIES = 5
# The workflow tries eight times each morning (so it survives summer/winter time and
# GitHub's late or skipped cron starts). The digest runs on the first try at or
# after this local hour, and only once per day.
DIGEST_EARLIEST_HOUR = 6
# Every story is tagged Math, AI or both. The top 5 has at least this many of each
# when enough good ones exist. The writer ranks WRITER_PICKS stories and the code
# picks the final 5 from them with this mix.
DIGEST_MIN_PER_TOPIC = 2
WRITER_PICKS = 8

# --- Breaking-news alerts ---------------------------------------------------
MAX_ALERTS_PER_DAY = 2
QUIET_HOURS = (23, 7)          # no alerts from 23:00 to 07:00 local; the digest catches them
ALERT_HN_MIN_POINTS = 250      # a story must be this big on Hacker News...
ALERT_HN_MIN_VELOCITY = 60     # ...or climbing this fast (points per hour)
ALERT_MIN_RELEVANCE = 8        # Haiku relevance score (1-10) needed to alert
ALERT_QUANTA_MIN_RELEVANCE = 9 # Quanta posts alert only if they're exceptional
ALERT_LAB_WINDOW_HOURS = 3     # lab posts this new can alert, if the model marks them "big"

# --- Models -----------------------------------------------------------------
PREFILTER_MODEL = "claude-haiku-5-5"   # cheap: reads ~1,000 titles a day
WRITER_MODEL = "claude-sonnet-5-5"     # writes the final stories

# --- arXiv --------------------------------------------------------------------
# One combined RSS feed: every math.* category plus cs.AI and cs.LG.
ARXIV_FEED = "https://rss.arxiv.org/rss/math+cs.AI+cs.LG"
ARXIV_EXCLUDE_PRIMARY = {"math.GM"}   # general math: where unvetted claims land

# Area weights multiply the relevance score. Your focus areas get a boost.
# (arXiv has no "linear algebra" category; it lives in math.RA, plus math.SP.)
AREA_WEIGHTS = {
    # analysis
    "math.CA": 1.3, "math.FA": 1.3, "math.AP": 1.25, "math.CV": 1.25,
    # number theory, combinatorics, logic
    "math.NT": 1.3, "math.CO": 1.3, "math.LO": 1.3,
    # linear algebra
    "math.RA": 1.25, "math.SP": 1.15,
    # AI
    "cs.AI": 0.95, "cs.LG": 0.9,
}
DEFAULT_MATH_WEIGHT = 1.0

AREA_NAMES = {
    "math.CA": "analysis", "math.FA": "functional analysis", "math.AP": "PDE",
    "math.CV": "complex analysis", "math.NT": "number theory", "math.CO": "combinatorics",
    "math.LO": "logic", "math.RA": "algebra", "math.SP": "spectral theory",
    "math.PR": "probability", "math.AG": "algebraic geometry", "math.GT": "topology",
    "math.OC": "optimization", "math.ST": "statistics", "math.NA": "numerical analysis",
    "math.DS": "dynamical systems", "math.HO": "math history", "math.GR": "group theory",
    "cs.AI": "AI", "cs.LG": "machine learning",
}

# --- AI ------------------------------------------------------------------------
# AI stories must be big: the pre-filter scores them, and AI-only stories below this
# score never reach the digest (math stories keep the math ranking above).
AI_MIN_RELEVANCE = 7
AI_MATH_BONUS = 2.0            # extra score for AI stories with a math angle (Lean, math benchmarks...)

# Lab blogs. Three have RSS; Anthropic is read from its sitemap and Meta from its blog
# page (neither has a feed), so those two can break if the sites change.
LABS = {
    # Model launches live at /claude-..., posts at /news/... and /research/...
    "Anthropic": {"sitemap": "https://www.anthropic.com/sitemap.xml",
                  "path": r"^/(?:news/[^/]+|research/[^/]+|claude-[a-z0-9-]+)/?$"},
    "OpenAI": {"rss": "https://openai.com/news/rss.xml", "skip": r"/business/|customer-stories"},
    "Google DeepMind": {"rss": "https://deepmind.google/blog/rss.xml"},
    "Meta AI": {"listing": "https://ai.meta.com/blog/",
                "link": r'href="(https://ai\.meta\.com/blog/[a-z0-9-]+/)"', "max_pages": 6,
                "alerts": False},   # 7 page loads per check: digest only
    "Mistral": {"rss": "https://mistral.ai/rss.xml"},
}
LAB_WINDOW_HOURS = 36
LAB_MAX_PAGES = 10             # pages read per lab per run, when there's no feed

# Hugging Face Daily Papers: the AI papers people upvote. Only well-upvoted ones count.
HF_PAPERS_API = "https://huggingface.co/api/daily_papers?limit=100"
HF_MIN_UPVOTES = 20
HF_WINDOW_HOURS = 36

# --- Hacker News (via the free Algolia API) ----------------------------------
HN_DIGEST_MIN_POINTS = 40
HN_DIGEST_WINDOW_HOURS = 26

# --- Quanta -----------------------------------------------------------------
QUANTA_FEED = "https://www.quantamagazine.org/feed/"
QUANTA_WINDOW_DAYS = 4
QUANTA_TOPIC_WEIGHTS = {"Mathematics": 1.3, "Computer Science": 1.2}
QUANTA_OTHER_WEIGHT = 0.8

# --- r/math (best effort: Reddit blocks most automated access) ----------------
REDDIT_FEED = "https://www.reddit.com/r/math/top/.rss?t=day"

# --- Ranking ------------------------------------------------------------------
PREFILTER_KEEP = {"arxiv_math": 25, "arxiv_ai": 15, "news": 20, "labs": 12, "hf": 10}
FINALISTS = {"arxiv_math": 10, "arxiv_ai": 5, "news": 12, "labs": 6, "hf": 4}

# --- Housekeeping -----------------------------------------------------------
STATE_PATH = "state/state.json"
DATA_DIR = "data"              # results for the website: data/days/<date>.json, kept forever
STATE_KEEP_DAYS = 21
USER_AGENT = "math-ai-newsbot/0.1 (personal news digest; github actions)"
HTTP_TIMEOUT = 20
