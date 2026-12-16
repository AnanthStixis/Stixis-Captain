"""Work-related use: does the person's latest message relate to the company's work?

A client can require that Captain keys are used for the company's work and nothing else.
That is an allow-list: a message is refused unless it shows a sign of work. It sits beside
the personal-use topics (personal_use.py), which catch private matters directly; this gate
also stops general chat that is not personal but not work either ("who is the prime
minister of Japan", "write a poem").

A message counts as work-related when it

- is technical: code, a technical term, a request about the work in hand (technical.py);
- names company or business work: clients, vendors, invoices, meetings and minutes, reports,
  proposals, HR and finance processes, compliance and audit, "our team", and so on;
- asks for help with a document or message (summarise, proofread, translate, draft ...),
  which is everyday office work; whether the content is private is the personal-use
  check's job;
- shares words with the AI system's purpose in the AI Register, or contains one of the
  company's own terms (`CAPTAIN_WORK_TERMS`: product, project and client names); or
- is only a greeting or a short go-ahead ("hi", "continue").

A short follow-up inside a conversation that was already clearly work ("make it blue")
is allowed; general chat is not, however the conversation began.

An optional model inside the client's perimeter (personal_use_model.py) may rescue a message
the keywords did not recognise: if it says the message is work-related, it is allowed.

Limits, stated honestly: these are English keyword patterns. A work question in the
vocabulary of one company's domain (an ingredient safety question to a cosmetics assistant)
is refused unless the purpose, the company terms or the model recognise it, and a private
request dressed in business words is let through. The policy (OPA) decides what to do with
the result (tier setting `work_only`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from captain.core.guardrails.technical import ONLY_SMALL_TALK, has_technical_signal

NOT_WORK_RELATED = "NOT_WORK_RELATED"  # the finding's entity

_PEOPLE = (
    r"(?:client|customer|vendor|supplier|partner|stakeholder|team|manager|boss|cfo|ceo|cto|coo"
    r"|director|hr|employees?|staff|colleagues?|board|committee|management|leadership"
    r"|candidate|recruiter|auditor|regulator|finance|sales|support|ops|operations)s?"
)

# One of these is enough.
_STRONG = re.compile(
    r"(?<![\w-])(?:"
    # messages and documents to work people
    rf"(?:e-?mail|mail|message|note|reply|response|follow-?up|notice|memo|letter|update|reminder|request|invite"
    rf"|announcement|summary|brief|report)\s+(?:to|for|from|about|on)\s+(?:the\s+|our\s+|my\s+|a\s+)?{_PEOPLE}"
    rf"|(?:minutes|mom|agenda|talking\s+points|status\s+(?:update|report)|weekly\s+(?:report|update)"
    r"|stand-?up|kick-?off|steering|retro(?:spective)?|one-?on-?one|1:1|town\s*hall|all-?hands)"
    # business and company language
    r"|clients?|customers?|vendors?|suppliers?|stakeholders?|invoices?|purchase\s+orders?"
    r"|proposals?|contracts?|statements?\s+of\s+work|sow|sla|rfp|tenders?|quotations?"
    r"|revenue|gross\s+margin|cost\s+overrun|cloud\s+costs?|kpis?|okrs?|roadmap"
    r"|quarterly|fiscal|forecast\w*|attrition|headcount|payroll|onboard\w*|offboard\w*"
    r"|appraisals?|performance\s+reviews?|job\s+descriptions?"
    r"|interview\s+questions?\s+for\s+(?:an?|the)\s+(?:\w+\s+){0,3}(?:candidate|engineer|developer|analyst"
    r"|tester|designer|position|role)|compliance|audit\w*|gdpr|iso\s*27001|soc\s*2|risk\s+register"
    r"|incident\s+response|sops?|workflows?|procurement|legal\s+team|crm|erp|sap|salesforce"
    r"|jira|confluence|sharepoint|excel|powerpoint|spreadsheets?|slides?|presentations?"
    r"|timesheets?|dashboards?|rollout|go-?live|migrations?|release\s+notes|sprints?|backlog|user\s+stor(?:y|ies)"
    r"|helpdesk|tickets?|deliverables?|stakeholder|vendor"
    r"|expense\s+(?:report|claim)s?|reimbursements?|notice\s+(?:period|days)|leave\s+policy"
    r"|(?:casual|sick|annual|earned|maternity|paternity|privilege)\s+leaves?|leaves?\s+(?:balance"
    r"|encashment|request|application)|payslip|salary\s+slip|form\s*16|provident\s+fund"
    r"|(?:password|security|privacy|data|retention|travel|expense|leave|hr|attendance"
    r"|remote\s+work|work\s+from\s+home|holiday)\s+polic(?:y|ies)|billing"
    r"|who\s+(?:owns|maintains|is\s+(?:the\s+)?(?:owner|responsible))|incidents?|post-?mortems?"
    r"|rca|root\s+cause|release\s+(?:freeze|date"
    r"|schedule|window|plan|cycle|notes?)|(?:code|change)\s+freeze|laptop\s+refresh"
    r"|hardware\s+refresh|device\s+refresh|meeting\s+rooms?|conference\s+rooms?"
    r"|holiday\s+calendar|purchase\s+requests?|approv(?:es|al|e)\s+(?:the\s+)?(?:purchase"
    r"|expense|leave|travel)"
    r"|(?:put|turn|convert|format|organi[sz]e)\s+(?:these|this|the|my)\s+(?:\w+\s+){1,2}(?:into|as|in)\s+"
    r"(?:a\s+)?(?:table|bullets?|bullet\s+points|list|summary|markdown|csv|json)"
    r"|hr|human\s+resources|paid\s+leaves?|days?\s+of\s+(?:paid\s+)?leaves?|leaves?\s+days?|pto"
    r"|gratuity|probation|increment|handover|hand-over|knowledge\s+transfer"
    r"|q[1-4]\s+(?:results|review|report|targets?)|nda|non-?disclosure"
    # the company and the person's place in it
    r"|(?:our|my)\s+(?:company|department|org|organi[sz]ation|office|project|product"
    r"|platform|process|policy|policies|customers?|clients?|vendors?|manager|boss)"
    r"|in\s+the\s+office"
    # everyday office help with a document or message
    r"|(?:summari[sz]e|proofread|rewrite|reword|paraphrase|translate|draft|outline|shorten"
    r"|rephrase|polish|edit)\s+(?:this|the|that|these|my|our|a|an)?\s*(?:\w+\s+){0,2}"
    r"(?:document|e-?mail|mail|paragraph|report|letter|text|notes?|minutes|proposal|contract"
    r"|presentation|message|policy|sentence|line|section|summary|copy|content)"
    r")(?![\w])",
    re.I,
)

# Everyday words common in office work: two DIFFERENT ones are needed.
_WEAK = re.compile(
    r"\b(process|policy|policies|plan|timeline|checklist|template|estimate|effort|risk"
    r"|review|training|feedback|deadline|schedule|task|resource|owner|priority|requirements?"
    r"|metrics?|analysis|documentation|approval|approve|escalat\w+|expense|claim|budget"
    r"|cost|quarter|monthly|weekly|annual|team|meeting|project|product|release|rollout"
    r"|procedure|guideline|standard|issue|complaint|delivery|shipment|order|payment"
    r"|stakeholders?|manager|work|document|communication|results|section|clause|downtime"
    r"|handover|findings|summary"
    # Everyday words that also fill private messages: only two together count as work.
    r"|follow-?up|takeaway|action\s+items?|company|companies|business|employee|colleague|department"
    r"|org(?:ani[sz]ation)?|leadership|agreement|confidential\w*|liabilit(?:y|ies)|indemnit\w+"
    r"|terms\s+and\s+conditions|profit|hiring|recruit\w*|interview\s+questions?)s?\b",
    re.I,
)

# A person's own private life and money. Everyday words such as "plan", "monthly" and "budget"
# are common in office work, so two of them used to be enough to pass a message like "plan my
# personal monthly household budget". With one of these in the message, those everyday words
# no longer count as work; a technical or business signal (_STRONG) still does.
# Plainly private: also overrides office words such as "excel" or "template" (but never a
# technical signal or one of the company's own terms).
_PRIVATE_HARD = re.compile(
    r"\b(?:households?|my\s+personal|personal\s+(?:\w+\s+){0,2}?(?:budget|finances?|loans?|savings"
    r"|taxes|investments?|expenses|money|life|use))\b"
    # my own relatives and my own household money (not "expenses": that can be a work claim)
    r"|\bmy\s+(?:own\s+)?(?:family|wife|husband|spouse|parents|mother|father|mom|dad|sister|brother"
    r"|son|daughter|kids?|children|girlfriend|boyfriend|in-?laws)(?:'s)?\b"
    r"|\bfamily\s+(?:dinner|lunch|meeting|trip|vacation|holiday|function|party|photos?|home|budget"
    r"|members?|gathering|reunion)\b"
    r"|\b(?:lose|losing|lost|gain|gaining)\s+\d+\s*(?:kgs?|kilos?|lbs?|pounds)\b|\bweight\s+(?:loss|gain)\b"
    r"|\bmy\s+(?:monthly\s+|weekly\s+)?(?:income|spending|savings)\b"
    r"|\b(?:track|manage|plan)\s+my\s+(?:monthly\s+|weekly\s+)?expenses\b",
    re.I,
)
_PRIVATE_LIFE = re.compile(
    r"\b(?:groceries|grocery"
    r"|my\s+(?:own\s+)?(?:budget|finances?|money|savings|salary|taxes|tax\s+returns?|loans?"
    r"|emi|mortgage|rent|investments?|insurance|retirement|diet|fitness|health|wedding|trip"
    r"|vacation|holiday|car|house|home|flat|apartment|kids?|children|family|wife|husband|spouse"
    r"|parents|girlfriend|boyfriend|dog|cat)"
    r"|(?:home|house|car)\s+(?:loan|rent|renovation|budget)|retirement\s+(?:plan|savings))\b",
    re.I,
)

# Words in a purpose that say nothing about the domain.
_PURPOSE_STOP = frozenset(
    "assistant assistants system systems company companies employee employees internal"
    " support general tool tools helper platform application service services staff users"
    " answer answers questions queries business workers chatbot copilot agent agents"
    " about their which would should could where there these those other helps help"
    " provides provide using used within across across".split()
)


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{5,}", text.lower())}


# A short instruction about what was just written: it only makes sense in a conversation that
# already passed the gate, and a refused request produced nothing to edit.
_FOLLOW_UP = re.compile(
    r"^\W*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:"
    r"(?:make|keep|write|say)\s+(?:it|this|that)\s+(?:a\s+bit\s+|a\s+little\s+|much\s+|even\s+)?"
    r"(?:more|less)\s+\w+"
    r"|(?:add|include|remove|delete|drop)\s+(?:a|an|the|more|some|another)?\s*(?:\w+\s+){0,3}"
    r"(?:section|paragraph|point|example|detail|risk|summary|heading|line|bullet|step|table"
    r"|chart|comment)s?\b.{0,40}"
    r"|try\s+again(?:\s+with\s+.{1,40})?"
    r"|(?:that|this|it)\s+(?:works|looks\s+good|is\s+fine|is\s+good)"
    r"|(?:thanks|thank\s+you)[,.!]?\s+(?:that|this|it)\s+(?:works|helps|is\s+great)"
    r"|looks\s+good(?:\s+to\s+me)?|that'?s\s+(?:fine|great|perfect|helpful)"
    r")\W*$",
    re.I,
)


# "what does this do" only makes sense about something the person attached or showed.
_DEICTIC = re.compile(
    r"\b(?:this|these|that|those|it|here|above|below)\b"
    r"|\bthe\s+(?:code|file|function|class|method|snippet|error|output|log|diff|changes?"
    r"|selection|test|query|script|page|result)\b",
    re.I,
)
# Plainly not about the work in hand, even when it follows a work message.
_GENERAL_CHAT = re.compile(
    r"^\W*(?:(?:who|what|when|where|which)\s+(?:is|are|was|were)\s+(?:the\s+)?(?:\w+\s+){0,4}?"
    r"(?:capital|president|prime\s+minister|population|richest|tallest|largest|weather|meaning"
    r"|best\s+(?:movie|song|place|restaurant|player))\b"
    r"|tell\s+me\s+(?:a|an|about)\b|write\s+(?:me\s+)?(?:a|an)\s+(?:poem|song|story|joke|haiku)\b)"
    r"|\b(?:joke|poem|riddle|horoscope|recipe|lyrics|baby|puppy|kitten|girlfriend|boyfriend"
    r"|crush|wedding|birthday)s?\b",
    re.I,
)
FOLLOW_UP_WORDS = 14  # a terse follow-up is this short

# A follow-up works on what the conversation already produced: it points back at it ("translate
# it", "the previous one", "same again") or opens with an edit of it ("make the button blue",
# "shorten the second paragraph"). A fresh question or a request to write something new
# ("calculate GST on 50000", "write a bio for ...") does none of this, so a work message earlier
# in the chat must not carry it.
_EDIT_VERBS = (
    "make|change|add|remove|delete|drop|rename|update|fix|move|replace|convert|translate"
    "|rewrite|reword|rephrase|shorten|lengthen|expand|summari[sz]e|simplify|reformat|format"
    "|sort|adjust|tweak|swap|undo|revert|continue|elaborate|proceed|retry|redo|turn|split|merge"
    "|combine|send|email|share|forward|copy|save|export|print|download|post"
)
_REFERENCE = (
    r"(?:it|them|this|that|these|those|the|above|previous|same|last|first|second|third|rest)"
)
_CONTINUES = re.compile(
    r"\b(?:above|previous|earlier|same|again|instead)\b"
    r"|\b(?:this|that)\s+one\b"
    r"|^\W*(?:shorter|longer|simpler|clearer|briefer|more|less|another)\b"
    r"|^\W*(?:and\s+)?(?:what|how)\s+about\b"
    # An edit that points at something already there ("make it blue", "translate the second
    # one"). Text in quotes or after a colon is new content, so it is not a follow-up
    # ('Translate "Good morning" into Kannada').
    r"|^\W*(?:(?:please|can\s+you|could\s+you|now|and|then|also)\s+)*(?:" + _EDIT_VERBS + r")\b"
    r"[^\"\u201c\u201d`:]*\b" + _REFERENCE + r"\b",
    re.I,
)


class WorkRelatedClassifier:
    name = "classifier:work"

    def __init__(self, terms: Sequence[str] = ()) -> None:
        cleaned = [t.strip() for t in terms if t.strip()]
        self._terms = (
            re.compile(
                r"(?<![\w-])(?:" + "|".join(re.escape(t) for t in cleaned) + r")(?![\w])",
                re.I,
            )
            if cleaned
            else None
        )

    def clearly(self, words: str) -> bool:
        """The message itself shows work: a technical or business signal (not a greeting)."""
        if has_technical_signal(words):
            return True
        if self._terms is not None and self._terms.search(words):
            return True
        if _PRIVATE_HARD.search(words):
            return False
        if _STRONG.search(words):
            return True
        if _PRIVATE_LIFE.search(words):  # everyday words do not make a private matter work
            return False
        return len({m.group(1).lower() for m in _WEAK.finditer(words)}) >= 2

    def related(
        self,
        words: str,
        purpose: str = "",
        *,
        context: bool = False,
        earlier_work: bool = False,
        personal_hint: bool = False,
    ) -> bool:
        """`words` is the person's own text (personal_use.person_words).

        context: a tool attached files or showed output next to the message.
        earlier_work: an earlier message in this conversation was clearly work.
        personal_hint: the personal-use topics saw something, even below the threshold.
        """
        if ONLY_SMALL_TALK.fullmatch(words) or self.clearly(words):
            return True
        if len(words) <= 120 and _FOLLOW_UP.match(words):
            return True
        if purpose and (_stems(purpose) - {w[:5] for w in _PURPOSE_STOP}) & _stems(words):
            return True
        # Short questions about what is in front of the person ("what does this do").
        if context and len(words) <= 200 and _DEICTIC.search(words):
            return True
        # A terse follow-up inside a conversation that is about work ("make it blue"). It has to
        # build on the earlier answer: being short is not enough, or any short request would
        # borrow the work label of an unrelated earlier message.
        terse = len(words.split()) <= FOLLOW_UP_WORDS
        return (
            earlier_work
            and terse
            and bool(_CONTINUES.search(words))
            and not personal_hint
            and not _GENERAL_CHAT.search(words)
        )
