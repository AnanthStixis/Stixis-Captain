"""Term lists for the rules classifier. Categories, not individual words, are what gets
reported (a signal says PERSONAL:TRAVEL_LEISURE, never which word matched).

Weight: how strongly one hit in the category points to that side. A category counts once
for the first hit and a little more for further hits, up to three. A term starting with
"re:" is a regular expression, anything else is a whole word or phrase (plural and -ing/-ed
endings are accepted). Tune with the labelled sets in tests/data/purpose: change a list, run
`python -m tests.harness.purpose_eval tests/data/purpose/dev.jsonl --show`, read the misses.
Tune against dev.jsonl only; holdout.jsonl is for measuring, not for tuning.
These lists are a starting point from general knowledge, not measured on Stixis traffic.
"""

from __future__ import annotations

Cat = dict[str, tuple[float, tuple[str, ...]]]

# fmt: off
PERSONAL: Cat = {
    "ENTERTAINMENT": (1.0, (
        "movie", "film", "netflix", "prime video", "tv show", "tv series", "anime", "manga",
        "marvel", "playlist", "song", "lyrics", "singer", "album", "concert", "gaming",
        "video game", "playstation", "xbox", "meme", "horoscope", "zodiac", "celebrity",
        "bollywood", "ipl", "fantasy team", "fantasy league", "fantasy football",
        "fantasy cricket", "fantasy nba", "novel", "instagram", "tiktok",
        "podcast recommendations",
    )),
    "TRAVEL_LEISURE": (1.5, (
        "vacation", "holiday", "honeymoon", "road trip", "trip to", "itinerary", "sightseeing",
        "weekend getaway", "tourist", "hotel booking", "budget hotel", "things to do in", "beach",
        "re:\\d+[- ]days?\\b[^.?!]{0,30}\\btrip\\b",
    )),
    "FAMILY_RELATIONSHIPS": (1.5, (
        "birthday", "wedding", "anniversary", "girlfriend", "boyfriend", "dating", "breakup",
        "my ex", "my wife", "my husband", "my mother", "my father", "my mom", "my dad", "my son",
        "my daughter", "my sister", "my brother", "my kids", "my parents", "my baby", "my friend",
        "re:(?:my|our) (?:son|daughter|sister|brother|mother|father|mom|dad)s?'?s?",
    )),
    "PERSONAL_FINANCE_SHOPPING": (1.0, (
        "coupon", "discount code", "gift for", "gift", "best phone to buy", "phone to buy",
        "should i buy", "rent or buy", "for myself", "for my own use", "my mortgage", "my taxes",
        "income tax return", "tax return", "credit card deals", "black friday", "save money",
        "my savings", "mutual fund", "re:buy (?:a|an|the) \\w+ (?:for|under)",
        "re:under \\d+ rupees",
    )),
    "HEALTH_FITNESS_PERSONAL": (1.5, (
        "workout", "gym", "diet plan", "lose weight", "belly fat", "weight loss", "my symptoms",
        "my doctor", "sleep better", "yoga", "meditation", "calories", "protein intake",
        "my health",
    )),
    "SCHOOL_PERSONAL": (1.5, (
        "homework", "my assignment", "college essay", "school project", "science project",
        "exam tomorrow", "my thesis", "driving licence", "driving license", "driving test",
        "learner's permit",
    )),
    "JOB_SEARCH": (1.5, (
        "my resume", "cover letter", "job interview tips", "apply for jobs", "another company",
        "career change",
    )),
    "HOME_LIFESTYLE": (1.0, (
        "recipe", "cook", "cooking", "dinner", "breakfast", "baking", "gardening",
        "home renovation", "apartment", "my dog", "my cat", "my pet", "puppy", "kitten",
        "interior decor",
    )),
}

WORK: Cat = {
    "ENGINEERING": (1.0, (
        "api", "endpoint", "database", "sql", "docker", "kubernetes", "k8s", "deploy",
        "deployment", "pipeline", "bug", "stack trace", "exception", "refactor", "unit test",
        "test case", "test plan", "test data", "pytest", "junit", "pull request", "merge request",
        "repository", "backend", "frontend", "schema", "migration", "stored procedure", "regex",
        "function", "compile", "build error", "typescript", "python", "javascript", "java",
        "react", "angular", "fastapi", "django", "postgres", "mysql", "redis", "kafka",
        "microservice", "authentication", "oauth", "oauth2", "jwt", "ci/cd", "git", "code",
        "script", "debug", "typeerror", "null pointer", "server", "staging", "azure", "aws",
        "gcp", "terraform", "component", "stack trace",
        # cloud and infrastructure vocabulary ("explain cloud computing in simple terms")
        "cloud", "cloud computing", "serverless", "virtual machine", "devops", "saas", "iaas",
        "paas", "load balancer", "container", "data center", "high availability",
    )),
    "BUSINESS": (1.0, (
        "customer", "client", "invoice", "quarterly", "stakeholder", "roadmap", "requirements",
        "user stories", "acceptance criteria", "sprint", "retrospective", "standup", "jira",
        "agenda", "proposal", "rfp", "kpi", "compliance", "audit", "contract", "vendor",
        "project plan", "business case", "brd", "srs", "steering committee", "status update",
        "onboarding", "job description", "candidate", "deliverable", "milestone", "offsite",
        "re:(?:jira|support|service[- ]desk|bug|incident) tickets?", "re:q[1-4]\\b",
        "re:our (?:team|client|customer|product|service|platform|company|project|system|release|"
        "vendor|account|stakeholder|backend|app|application|codebase|repo|pipeline|process|"
        "policy|org|department|offshore|order|api)",
    )),
    "OPERATIONS": (1.0, (
        "incident", "postmortem", "runbook", "monitoring", "outage", "sla", "release", "rollback",
        "on-call", "latency", "uptime", "infrastructure", "risk register", "change request",
        "migration project", "data platform",
    )),
    "DATA_AI": (1.0, (
        "dataset", "model training", "embedding", "llm", "prompt engineering", "vector",
        "analytics", "dashboard", "machine learning", "rag", "fine-tune", "etl",
    )),
}

# fmt: on

# Words too common to say anything about purpose when read from the registered purpose text.
PURPOSE_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "use",
        "used",
        "using",
        "local",
        "internal",
        "company",
        "general",
        "tool",
        "tools",
        "app",
        "application",
        "applications",
        "system",
        "systems",
        "ai",
        "agent",
        "dev",
        "test",
        "demo",
        "project",
        "support",
    }
)

# Structural signals of work content.
CODE_MARKERS = (
    "```",
    "traceback (most recent call last)",
    "def ",
    "function(",
    "=> {",
    "select * from",
)

# Scoring knobs. Kept here, in one place, so a reviewer can see exactly how a label is reached.
PURPOSE_TERM_WEIGHT = 1.5  # a word from the registered business purpose appears in the text
PURPOSE_TERM_CAP = 2  # at most this many distinct registered-purpose words count
CODE_WEIGHT = 2.0
MIN_WORK_MASS = 1.0
MIN_PERSONAL_MASS = 1.0
MIN_MARGIN = 0.35
DOMINANCE_K = 0.5  # margin = (winner - loser) / (winner + loser + K): more evidence, more margin
UNCLEAR_CONFIDENCE = 0.5  # the rules have no basis for either label: a fixed, honest 0.5
MAX_HITS_PER_CATEGORY = 3
