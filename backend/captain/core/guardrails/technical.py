"""Is the person's latest message about coding or technology?

One kind of work signal for the work-related gate (work.py). A message counts as technical
when it has

- code in it (backticks, identifiers like `get_user` or `getUser`, file names, SQL, a
  stack trace, a command such as `git push`), or
- one clear technical term ("python", "API", "debug", "docker", "database"), or
- two different everyday words with a technical sense ("test" and "server"), or
- a request about the work in front of the person ("fix this", "why is it failing").

A message that is only a greeting or a short go-ahead ("hi", "yes", "continue") also counts,
so a conversation can start and carry on. Nothing is carried over from earlier turns.

Limits, stated honestly: English keyword patterns. A technical question that uses none of
the signals is not recognised, and a non-technical one dressed in technical words is.
"""

from __future__ import annotations

import re

from captain.core.guardrails.personal_use import CODE

# Greetings and short go-aheads: the WHOLE message must be made of these.
_SMALL_TALK = (
    r"hi|hii+|hello|hey|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|ok|okay"
    r"|yes|yeah|yep|no|nope|sure|please|great|good|nice|cool|perfect|done|next|continue"
    r"|proceed|go\s+ahead|go\s+on|do\s+it|try\s+again|retry|undo|revert|stop"
    r"|do\s+the\s+same|same\s+again|make\s+it\s+(?:shorter|simpler|faster|cleaner)"
)
ONLY_SMALL_TALK = re.compile(rf"(?:\W*\b(?:{_SMALL_TALK})\b){{1,5}}\W*", re.I)

# One of these is enough.
_STRONG = re.compile(
    r"(?<![\w.])(?:"
    # languages and frameworks
    r"python|java\s?script|typescript|java(?!\s+(?:coffee|island))|golang|kotlin|php"
    r"|scala|perl|dart|flutter|c\+\+|c#|\.net|asp\.net|html5?|css3?|sass|json|ya?ml|xml"
    r"|sql|nosql|pl/sql|node\.?js|react\.?js|react\s+(?:component|hook|app|native)|angular"
    r"|vue(?:\.js)?|next\.?js|django|flask|fastapi|spring\s+boot|laravel|pytest|junit"
    # tools and platforms
    r"|docker\w*|kubernetes|k8s|helm\s+chart|terraform|opentofu|ansible|jenkins|git|github"
    r"|gitlab|bitbucket|linux|ubuntu|powershell|bash|shell\s+script|aws|azure|gcp"
    r"|postgres\w*|mysql|sqlite|mongodb|redis|kafka|rabbitmq|nginx|npm|yarn|pnpm|pip|maven"
    r"|gradle|vs\s?code|intellij|swagger|openapi|graphql|rego|opa|webpack|vite|eslint|ruff"
    # concepts
    r"|apis?|sdks?|endpoints?|databases?|back[\s-]?end|front[\s-]?end|full[\s-]?stack"
    r"|micro[\s-]?services?|repositor(?:y|ies)|repo|pull\s+request|merge\s+conflict"
    r"|compil(?:e|es|ed|er|ing|ation)|debug\w*|refactor\w*|deploy\w*|programming|programmer"
    r"|(?<!dress\s)(?<!pin\s)(?<!zip\s)(?<!promo\s)(?<!coupon\s)(?<!area\s)cod(?:e|ing)"
    r"(?!\s+of\s+conduct)|codebase|developers?|dev[\s-]?ops|ci\s?/\s?cd|algorithms?"
    r"|reg(?:ular\s+)?ex(?:pressions?)?|stack\s*trace|trace\s?back|unit\s+tests?"
    r"|integration\s+tests?|test\s+cases?|bugs?|https?|dns|ssl|tls|oauth2?|jwt|ssh|vpn"
    r"|firewall|ip\s+address|localhost|encrypt\w*|decrypt\w*|authenticat\w*|authoriz\w*"
    r"|webhooks?|websockets?|llms?|machine\s+learning|neural\s+network|software"
    # cloud and infrastructure: "cloud" alone is not enough ("cloud storage for my photos")
    r"|cloud\s+(?:computing|native|infrastructure|migration|platforms?|providers?|architecture)"
    r"|serverless|saas|iaas|paas|virtual\s+machines?|load\s+balanc\w+|data\s+cent(?:er|re)s?"
    r"|source\s+control|syntax|runtime|boolean|integer|null\s+pointer|seg(?:mentation\s+)?"
    r"fault|memory\s+leak|async(?:hronous)?|recursion|data\s+structures?|time\s+complexity"
    r"|(?:in|on|to)\s+(?:qa|uat|staging|prod)"
    r"|downtime|outages?|uptime|latency|throughput|(?:left|right|inner|outer|cross|full)\s+joins?"
    r"|primary\s+key|foreign\s+key|crash\s?loop\w*|kubectl|cors|csv|json|orm"
    r"|mock(?:s|ed|ing)?\s+(?:the|a|an|out|up|this|that|data|api|service|server|database)"
    r"|stubs?|fixtures?|payment\s+gateway|api\s+gateway|branching|rebase|cherry-?pick|monorepo"
    r"|paginat\w+|sortable|bump(?:ed|ing)?|semver|heap|jvm|generics?|enums?|lint\w*|markdown"
    r"|(?:add|write|improve|remove|fix)\s+(?:the\s+|some\s+|more\s+)?(?:types?|tests?|docs?"
    r"|documentation|comments?|logging|validation|caching|pagination|retries|tracing|metrics"
    r"|assertions)\b"
    r"|version\s+(?:number|bump)|(?:squash|amend|revert)\s+(?:the\s+|my\s+|these\s+)?commits?"
    r"|cron(?:\s?job|tab)?|utc|time\s?zones?|timestamps?|timeouts?|retry|retries|payload|logic"
    r"|(?:last|previous|my)\s+commit|commit\s+(?:message|hash|history)|design\s+pattern"
    r"|(?:memory|cpu|disk)\s+(?:usage|leak|spike)|sample\s+data|test\s+data|on\s+(?:every\s+)?push"
    r"|button|navbar|modal|dropdown|checkbox|tooltip|(?:cent(?:er|re)|align|resize)\s+(?:the\s+)?"
    r"(?:text|div|image|header|footer|page|layout|table)|shared\s+drive|network\s+drive|wi-?fi"
    r"|printer|it\s+helpdesk|password\s+reset|(?:request|get)\s+access\s+to|access\s+request"
    r"|(?:optimi[sz]e|tune|speed\s+up|profile|benchmark)\s+(?:this|the|my|our)\s+(?:\w+\s+)?"
    r"(?:query|queries|code|function|script|build|pipeline|page|api|service|app)"
    r"|dependenc(?:y|ies)|environment\s+variables?|error\s+handling|logging"
    r"|(?:add|write|improve)\s+(?:the\s+|some\s+)?(?:comments|docstrings?|type\s+hints)"
    r"|(?:write|create|implement|build)\s+(?:me\s+)?(?:a|an|the)\s+(?:\w+\s+)?"
    r"(?:function|method|class|script|query|program)"
    r")(?![\w])",
    re.I,
)

# Everyday words with a technical sense: two DIFFERENT ones are needed.
_WEAK = re.compile(
    r"\b(class|test|error|exception|build|server|client|file|folder|director|table|column"
    r"|field|script|app|application|system|service|function|method|variable|object|array"
    r"|string|loop|value|library|package|module|framework|program|query|queries|schema"
    r"|key|token|request|response|log|config|configuration|network|memory|cache|thread"
    r"|commit|branch|merge|pipeline|container|cluster|port|button|page|screen|login"
    r"|install|version|crash|fail|failing|failed|timeout|migration|model|interface"
    r"|project|command|terminal|console|dashboard|validation|fix|debug|resolve|troubleshoot"
    r"|investigate|upgrade|patch|rollback|hang|freeze|stuck|usage|load|slow|slowly|data"
    r"|growing|startup)(?:s|es|ed|ing)?\b",
    re.I,
)

# A request about what the person is working on, with no subject named.
_ABOUT_THE_WORK = re.compile(
    r"^\W*(?:/(?:fix|explain|tests?|docs?|init|review|compact|optimi[sz]e)\b"
    r"|(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:fix|explain|optimi[sz]e|review|rename"
    r"|simplify|document|format|lint|run)\s+(?:this|it|that|these|the\s+above)\W*$)"
    r"|\b(?:why\s+(?:is|does|did)\s+(?:this|it|that)\s+(?:not\s+work(?:ing)?|fail(?:ing)?"
    r"|crash(?:ing)?|break(?:ing)?)|(?:this|that|it(?:'?s)?)\s+(?:is\s+)?(?:still\s+)?(?:not\s+working"
    r"|failing|throwing)|(?:same|still\s+(?:the\s+)?same)\s+error)\b",
    re.I,
)

_TRACE = re.compile(
    r"\b\w+(?:Error|Exception)\b|^\s+at\s+[\w.$<>]+\(.*:\d+\)|=>|\);|\s(?:==|!=|&&|\|\|)\s"
    r"|\b[A-Za-z]:\\\w|(?<!\w)/(?:api|v\d)/\w",
    re.M,
)


def is_technical(words: str) -> bool:
    """`words` is the person's own text (personal_use.person_words). Greetings count."""
    return bool(ONLY_SMALL_TALK.fullmatch(words)) or has_technical_signal(words)


def has_technical_signal(words: str) -> bool:
    """Code, a technical term, or a request about the work in hand."""
    if CODE.search(words) or _TRACE.search(words) or _STRONG.search(words):
        return True
    if _ABOUT_THE_WORK.search(words):
        return True
    return len({m.group(1).lower() for m in _WEAK.finditer(words)}) >= 2
