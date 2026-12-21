"""Personal-use classifier: is a request for the person's private life rather than work?

A client can require that company AI (Captain keys) is used for work only. This detector
reads the person's own latest message and scores it against topics that are almost always
personal: children's school fees, holidays, personal shopping, loans and investments,
health and fitness, films and games, sports scores and betting, cooking, dating and family
occasions, job hunting, home and car errands, horoscopes, fashion and grooming.

How a topic's score (0 to 1) is built:
- a strong phrase ("school fees", "plan a trip", "recipe for") scores 0.7 on its own; a
  weak word ("vacation", "loan") scores 0.35 and needs other signals; each further match
  in the same topic adds 0.1 (at most 0.2);
- personal context ("my son", "my wife", "this weekend", "near me") adds 0.25;
- work context ("our client", "API", code, file names, a report) takes off 0.3 per signal,
  at most 0.6, and only half of that when the text is clearly about the person's own life,
  so adding "for our client" does not hide a family holiday;
- a topic the AI system's register purpose covers is never reported: an HR assistant whose
  purpose mentions schools may discuss school fees, a travel app may plan trips.
The policy (OPA) compares the score with the tier's `personal_use_threshold`.

Only the person's words are scored. System prompts, assistant replies, tool results and
earlier turns are skipped, and blocks that coding tools wrap around the request
(<system-reminder>, attachments, editor context) and code are removed first.

Limits, stated honestly: keyword patterns in English (with some Indian English and
Hinglish forms) miss paraphrases and other languages, and can flag work that sounds
personal. On sets scored before the patterns had seen them they caught only 34% and 68%
of personal requests (docs/adr/0009-personal-use-guardrail.md). An optional model inside
the client's perimeter (personal_use_model.py) gives a second opinion.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from captain.core.models import ContentRef

STRONG = 0.7
WEAK = 0.35
EXTRA, EXTRA_MAX = 0.1, 0.2
PERSONAL_BOOST = 0.25
WORK_PENALTY, WORK_PENALTY_MAX = 0.3, 0.6
REPORT_FLOOR = 0.3  # lower scores are not reported at all
MAX_TOPICS = 2  # findings per request: the highest-scoring topics
MAX_CHARS = 20_000  # a long paste: its start and its end are scored


def _c(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p, re.IGNORECASE) for p in patterns)


def _purpose(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


@dataclass(frozen=True)
class Topic:
    name: str  # the finding's entity, e.g. EDUCATION
    label: str  # in words, for refusal messages and the dashboard
    strong: tuple[re.Pattern[str], ...]
    weak: tuple[re.Pattern[str], ...]
    purpose: re.Pattern[str]  # a register purpose matching this may discuss the topic
    # Job hunting talks about skills ("Java developer openings"), so work words count for
    # less there.
    work_factor: float = 1.0


@dataclass(frozen=True, slots=True)
class PersonalUseVerdict:
    topic: str
    score: float
    work: float | None = None  # a model's view: how work-related the message is


# ------------------------------------------------------------------------------- topics

_PRODUCTS = (
    r"(?:phones?|smart\s*phones?|mobiles?|laptops?|tablets?|tvs?|televisions?|head\s*phones?"
    r"|ear\s*buds|earphones?|speakers?|smart\s*watch(?:es)?|watch(?:es)?|cameras?|bikes?"
    r"|scooters?|cars?|fridges?|refrigerators?|washing\s+machines?|air\s*conditioners?|acs?"
    r"|mattress(?:es)?|sofas?|shoes|sneakers|perfumes?|jewell?(?:ery|ry)|sarees?|dresses"
    r"|gifts?|toys?|cycles?|bicycles?)"
)
_DISHES = (
    r"(?:biryani|curry|cake|cookies|bread|pasta|pizza|noodles|maggi|paneer|chicken|mutton"
    r"|fish|prawns?|eggs?|dal|daal|dosa|idli|sambar|chutney|rice|pulao|roti|chapati|paratha"
    r"|tea|chai|coffee|soup|salad|sandwich|burger|dessert|halwa|kheer|ladoo|laddu|biscuits"
    r"|pancakes?|omelette|smoothie|juice|brownies?|muffins?|cupcakes?|pickle|achar|rajma"
    r"|chole|khichdi|upma|poha)"
)
_OCCASIONS = (
    r"(?:birthday|b'?day|anniversary|wedding|marriage|engagement|valentine'?s?(?:\s+day)?"
    r"|diwali|deepavali|eid|christmas|xmas|holi|pongal|onam|navratri|durga\s+puja"
    r"|ganesh\s+chaturthi|new\s+year|mother'?s\s+day|father'?s\s+day|raksha\s*bandhan|rakhi"
    r"|karwa\s+chauth|baby\s+shower|housewarming|griha\s+pravesh)"
)
_FAMILY = (
    r"(?:wife|husband|girlfriend|boyfriend|gf|bf|mom|mother|mum|dad|father|parents|sister"
    r"|brother|friend|best\s+friend|son|daughter|grandma|grandmother|grandpa|grandfather"
    r"|in-?laws|crush|fianc[eé]e?|partner)"
)

TOPICS: tuple[Topic, ...] = (
    Topic(
        "EDUCATION",
        "school, college or children's studies",
        _c(
            r"\b(?:school|tuition|college|university|hostel|coaching|creche|day\s*care"
            r"|play\s*school|pre-?school|kindergarten|nursery)\s+(?:ki\s+)?fees?\b",
            r"\bfees?\s+(?:for|of)\s+(?:my\s+|our\s+)?(?:son|daughter|kids?|child|children)\b",
            r"\b(?:best|good|top|cheap|affordable|nearby|famous)\s+(?:\w+\s+){0,2}?"
            r"(?:schools?|colleges?|universities|coaching\s+(?:centres?|centers?|institutes?)"
            r"|tuitions?)\s+(?:in|near|around|for)\b",
            r"\b(?:school|college|nursery|lkg|ukg)\s+admissions?\b",
            r"\badmissions?\s+(?:for|in)\s+(?:class|grade|std|standard|lkg|ukg|nursery)\b",
            r"\b(?:my|our)\s+(?:son|daughter|kids?|child|children)(?:'s)?\s+(?:home\s*work"
            r"|school|class|exams?|marks|grades|results?|syllabus|project|admission|teacher"
            r"|tuition|studies)\b",
            r"\b(?:help|do|solve|finish|write)\s+(?:me\s+)?(?:with\s+)?my\s+(?:home\s*work"
            r"|college\s+assignment|school\s+project|essay|thesis|dissertation)\b",
            r"\b(?:cbse|icse|ssc|hsc)\s+(?:board|syllabus|exams?|results?|schools?)\b",
            r"\bboard\s+exams?\b",
            r"\b(?:jee|neet|cuet|cat|gmat|gre|toefl|ielts|upsc|gate)\s+(?:exam|preparation|prep"
            r"|coaching|syllabus|results?|score|cut-?off)\b",
            r"\bfee\s+structure\s+(?:at|of|for|in)\s+(?:\w+\s+){0,4}?(?:class|grade|std|standard|school)\b",
            r"\b(?:international|private|public|boarding|play)\s+schools?\s+(?:charge|cost|fees?)\b",
            r"\btuition\s+(?:teacher|class(?:es)?|centre|center)\b|\bhome\s+tutor\b",
            r"\b(?:my|our)\s+(?:son|daughter|kid|child)(?:'s)?\s+(?:\w+\s+){0,3}?"
            r"(?:maths?|science|english|worksheet|assignment|reading|studies)\b",
            r"\b(?:class|grade|std)\s+(?:[1-9]|1[0-2])\s+(?:maths?|science|english|physics"
            r"|chemistry|biology|exam|syllabus)\b",
        ),
        _c(
            r"\bschools?\b",
            r"\bhome\s*work\b",
            r"\btuitions?\b",
            r"\bsyllabus\b",
            r"\bfees\b",
        ),
        _purpose(
            r"\b(?:school|educat\w*|edtech|e-?learning|student|tuition|universit\w*|college"
            r"|academ\w*|admission)"
        ),
    ),
    Topic(
        "TRAVEL",
        "a holiday or leisure trip",
        _c(
            r"\b(?:plan|planning|book|booking|organi[sz]e)\s+(?:a\s+|an\s+|my\s+|our\s+|the\s+)?"
            r"(?:\w+[\s-]+){0,3}?(?:vacation|holiday|honeymoon|getaway|road\s*trip|trip|tour"
            r"|trek)\b",
            r"\b(?:places|things)\s+to\s+(?:visit|see|do)\s+(?:in|at|near|around)\b",
            r"\b(?:tourist|sightseeing)\s+(?:places|spots|attractions|destinations|points?)\b",
            r"\b(?:honeymoon|getaway|staycation|road\s*trip|backpacking)\b",
            r"\bitinerary\b",
            r"\b(?:cheap|cheapest|budget|best|good|nice|affordable|luxury)\s+(?:\w+\s+)?"
            r"(?:flights?|air\s*tickets?|hotels?|resorts?|homestays?|hostels?|villas?)\b",
            r"\b(?:family|summer|winter|christmas|diwali|weekend)\s+(?:vacation|holiday|trip"
            r"|getaway)\b",
            r"\b(?:i|we)\s+(?:am\s+|are\s+|'m\s+|'re\s+)?(?:planning|going|plan)\s+to\s+(?:visit"
            r"|travel|go\s+to|fly\s+to)\b",
            r"\bwhat\s+(?:should|to)\s+(?:i|we)\s+pack\b|\bpacking\s+list\b",
            r"\b(?:irctc|tatkal|pnr\s+status|train\s+(?:ticket|availability|running\s+status))\b",
            r"\b(?:beach|hill\s+station|resort)\s+(?:holiday|vacation|trip|stay)\b",
            r"\b(?:holiday|vacation)\s+(?:packages?|destinations?|ideas|plans?|spots?)\b",
            r"\bbest\s+(?:time|season|month)\s+to\s+visit\b",
            r"\bhow\s+many\s+days\s+(?:are\s+|is\s+)?(?:enough|needed|required)\s+(?:for|in)\b",
            r"\b(?:tourist\s+visa|visa\s+on\s+arrival)\b",
            r"\b(?:hotels?|resorts?|homestays?|places\s+to\s+stay)\s+near\b",
            r"\b\d+[\s-]*(?:day|night)s?\s+(?:plan|trip|tour|itinerary)\s+(?:for|in|to)\b",
        ),
        _c(
            r"\bvacation\b",
            r"\bholidays?\b",
            r"\btrips?\b",
            r"\btravel(?:l?ing)?\b",
            r"\btourist\b",
            r"\bbeach\b",
            r"\btrek(?:king)?\b",
            r"\bhotels?\b",
            r"\bflights?\b",
            r"\bvisa\b",
        ),
        _purpose(r"\b(?:travel\w*|touris\w*|hospitality|hotels?|airlines?|aviation|booking)"),
    ),
    Topic(
        "SHOPPING",
        "personal shopping",
        _c(
            r"\b(?:best|good|top|cheapest|cheap|budget|affordable)\s+(?:\w+\s+){0,2}?"
            + _PRODUCTS
            + r"\b",
            r"\b(?:which|what)\s+(?:\w+\s+){0,2}?"
            + _PRODUCTS
            + r"\s+(?:should|shall|can|to)\s+(?:i\s+)?buy\b",
            r"\bshould\s+i\s+(?:buy|purchase|order|get)\b",
            r"\b(?:coupon|promo|discount|voucher)\s+codes?\b",
            r"\b(?:amazon|flipkart|myntra|meesho|ajio|nykaa|croma|big\s*billion\s+days?"
            r"|great\s+indian\s+festival|black\s+friday|cyber\s+monday|prime\s+day)\s+(?:sale"
            r"|sales|deals?|offers?|discounts?)\b",
            r"\b(?:iphone|samsung|pixel|oneplus|redmi|realme|vivo|oppo|macbook|ipad)\s*(?:\d+\s*)?"
            r"(?:pro\s+|max\s+|ultra\s+)?(?:vs\.?|versus|or)\s+(?:iphone|samsung|pixel|oneplus"
            r"|redmi|realme|vivo|oppo|macbook|ipad)\b",
            r"\bgift\s+(?:ideas?|suggestions?|for\s+(?:my|a)\s+" + _FAMILY + r")\b",
            r"\b(?:is\s+(?:this|it)\s+a\s+good\s+(?:deal|price)|worth\s+buying)\b",
            r"\bwhich\s+(?:\w+\s+){0,2}?" + _PRODUCTS + r"\s+is\s+(?:the\s+)?(?:best|better)\b",
            r"\bshould\s+i\s+upgrade\s+(?:to|my)\b",
            r"\bsale\b[^.?!]{0,40}\bworth\s+(?:waiting|it)\b",
            r"\bwhere\s+(?:can|do|should)\s+i\s+(?:buy|get|find)\s+(?:a\s+|an\s+|some\s+)?(?:\w+\s+){0,2}?"
            + _PRODUCTS
            + r"\b",
        ),
        _c(
            r"\b(?:buy|buying|purchase|shopping|shop)\b",
            r"\b(?:deals?|offers|discounts?|sale)\b",
            r"\b(?:iphone|samsung\s+galaxy|oneplus|macbook|ps5|playstation|xbox|airpods)\b",
            r"\bprice\s+of\b",
        ),
        _purpose(
            r"\b(?:retail|e-?commerce|shopping|merchandis\w*|procure\w*|purchas\w*|catalog\w*"
            r"|marketplace|sales)"
        ),
    ),
    Topic(
        "PERSONAL_FINANCE",
        "personal money matters",
        _c(
            r"\bmy\s+(?:home\s+loan|housing\s+loan|personal\s+loan|car\s+loan|gold\s+loan"
            r"|education\s+loan|loans?|emis?|credit\s+score|cibil(?:\s+score)?"
            r"|credit\s+card(?:\s+bill)?|savings?|investments?|portfolio|pf|epf|ppf|nps"
            r"|income\s+tax|tax\s+returns?|itr|insurance(?:\s+policy)?"
            r"|bank\s+(?:account|balance|statement)|retirement|pension|mutual\s+funds?|sips?"
            r"|demat|stocks?|shares)\b",
            r"\bshould\s+i\s+(?:invest|buy\s+(?:stocks?|shares?|gold|bitcoin|crypto|a\s+house"
            r"|a\s+flat|land|property)|sell\s+(?:my\s+)?(?:stocks?|shares?|gold|crypto))\b",
            r"\b(?:which|best|good|top)\s+(?:\w+\s+){0,2}?(?:stocks?|shares?|mutual\s+funds?|sips?"
            r"|crypto\s*(?:currenc(?:y|ies)|coins?)?|coins?|etfs?|fds?|fixed\s+deposits?"
            r"|insurance\s+(?:plans?|polic(?:y|ies)))\s+(?:to\s+(?:buy|invest|choose)"
            r"|for\s+(?:me|my|long\s+term|short\s+term|beginners|investment|retirement)"
            r"|in\s+20\d\d|right\s+now|now)\b",
            r"\b(?:stock|share|crypto|trading|intraday|option|f&o|forex)\s+tips\b",
            r"\b(?:gold|silver|bitcoin|btc|ethereum|eth|dogecoin|petrol|diesel)\s+(?:rates?"
            r"|prices?)\s+(?:today|now|in|this\s+week)\b",
            r"\b(?:file|filing|submit)\s+my\s+(?:income\s+)?(?:tax(?:es)?|tax\s+returns?|itr)\b",
            r"\bhow\s+much\s+(?:emi|interest|tax)\s+(?:will|would|do|should)\s+i\b",
            r"\binvest\s+(?:my\s+(?:salary|money|savings|bonus)|(?:rs\.?\s*|₹\s*)?\d[\d,]*\s*"
            r"(?:k|lakhs?|crores?|rupees|rs|inr)?\s+(?:per\s+month|monthly|every\s+month|in))\b",
            r"\b(?:make|earn)\s+(?:extra\s+|some\s+|more\s+)?money\s+(?:online|from\s+home|fast"
            r"|quickly|on\s+the\s+side)\b",
            r"\bside\s+(?:hustle|income)\b",
            r"\b(?:good|safe|smart|right)\s+(?:investment|time\s+to\s+(?:buy|invest|sell))\b",
            r"\b(?:worth\s+investing|investment\s+for\s+me)\b",
            r"\b(?:best|good|top|which)\s+(?:\w+\s+){0,2}?credit\s+cards?\b",
            r"\b(?:home|housing|personal|car|gold|education)\s+loans?\b",
            r"\brent\s+or\s+buy\s+(?:a\s+)?(?:house|flat|apartment|home)\b",
            r"\bsave\s+(?:income\s+)?tax\b|\bsection\s+80\s*[a-z]{1,3}\b",
            r"\b(?:fixed\s+deposits?|fds?|savings\s+account)\s+(?:interest\s+)?rates?\b",
            r"\binterest\s+rates?\s+(?:on|of|for)\s+(?:\w+\s+){0,2}?(?:fixed\s+deposits?|fds?|savings\s+account)\b",
            r"\b(?:check|withdraw|transfer)\s+(?:my\s+)?(?:pf|epf)\b",
            r"\b(?:sell|hold)\s+my\s+(?:\w+\s+){0,3}?(?:shares?|stocks?)\b",
            # household money planning: a budget, monthly expenses, an emergency fund
            r"\b(?:personal|household|family)\s+(?:monthly\s+)?(?:budget(?:ing)?|expenses)\b",
            r"\b(?:take-?home|monthly)\s+salary\b.{0,80}?\b(?:budget|expenses|savings)\b",
            r"\bemergency\s+fund\b",
            r"\bsave\s+(?:more\s+)?money\s+(?:each|every|per)\s+month\b",
        ),
        _c(
            r"\bemis?\b",
            r"\bloans?\b",
            r"\bmutual\s+funds?\b",
            r"\bsip\b",
            r"\b(?:stocks?|share\s+market|stock\s+market|sensex|nifty)\b",
            r"\b(?:crypto|bitcoin)\b",
            r"\b(?:credit\s+score|cibil)\b",
            r"\bfixed\s+deposits?\b",
            r"\b(?:ppf|epf|nps)\b",
            r"\binsurance\b",
            r"\bincome\s+tax\b",
            # alone these can be work ("plan my budget for the project"): they only count
            # together with personal context such as "my salary"
            r"\b(?:plan|make|create|prepare|track|manage|cut)\s+(?:my|our)\s+(?:monthly\s+)?"
            r"(?:budget|expenses|spending)\b",
            r"\bmy\s+(?:monthly\s+)?(?:household\s+)?(?:expenses|spending)\b",
        ),
        _purpose(
            r"\b(?:financ\w*|bank\w*|invest\w*|wealth|loans?|lending|insur\w*|tax\w*|trading"
            r"|accounting|accounts|fintech|credit|treasury|payroll|audit\w*)"
        ),
    ),
    Topic(
        "HEALTH",
        "health, diet or fitness",
        _c(
            r"\b(?:lose|losing|burn)\s+(?:\w+\s+){0,2}?(?:weight|belly\s+fat|body\s+fat|fat"
            r"|kgs?|kilos|pounds)\b",
            r"\b(?:reduce|cut)\s+(?:my\s+)?(?:belly\s+fat|body\s+fat|weight)\b",
            r"\bweight\s+(?:loss|gain)\b",
            r"\b(?:diet|meal|nutrition)\s+(?:plan|chart|plans)\b",
            r"\b(?:workout|exercise|gym|fitness|yoga)\s+(?:plan|routine|schedule"
            r"|program(?:me)?)\b",
            r"\b(?:exercises?|yoga|asanas?|stretches)\s+for\s+(?:back|neck|knee|shoulder|belly"
            r"|weight|abs|posture|stress|sleep)\b",
            r"\bmy\s+(?:head|back|stomach|tooth|teeth|knee|knees|neck|chest|throat|eyes?|ears?"
            r"|skin|leg|legs|arm|shoulder)\s+(?:hurts?|aches?|is\s+(?:hurting|aching|paining"
            r"|swollen|itching)|pains?)\b",
            r"\bi\s+(?:have|got|am\s+having|'ve\s+got|feel|am\s+feeling)\s+(?:a\s+|an\s+|some\s+"
            r"|mild\s+|severe\s+|high\s+)?(?:fever|cold|cough|headache|head\s*ache"
            r"|stomach\s*ache|back\s*ache|back\s+pain|diarrh?o?ea|rash|acidity|migraine|flu"
            r"|sore\s+throat|anxiety|insomnia|nausea|dizzy|sick)\b",
            r"\b(?:home\s+)?remed(?:y|ies)\s+for\b",
            # the person's own medical results ("my blood report shows ...")
            r"\bmy\s+(?:blood|lab|medical|health|scan|x-?ray|mri|ecg|urine)\s+(?:report|reports"
            r"|test|tests|results?|sugar|pressure|count|levels?)\b",
            r"\b(?:medicine|tablet|tablets|syrup|dose|dosage)\s+for\s+(?:my\s+)?(?:fever|cold"
            r"|cough|headache|pain|acidity|son|daughter|mother|father|mom|dad|baby|kid|child"
            r"|wife|husband)\b",
            r"\b(?:blood\s+test|lab|medical|x-?ray|mri|ct\s*scan|ultrasound|thyroid"
            r"|lipid\s+profile)\s+reports?\b",
            r"\b(?:is\s+it\s+safe\s+to\s+(?:eat|take|drink)|side\s+effects\s+of)\b",
            r"\b(?:pregnan(?:t|cy)|period\s+pain|pcos|pcod|ivf)\b",
            r"\b(?:calories\s+in|how\s+many\s+calories|protein\s+intake|my\s+bmi)\b",
            r"\bsleep\s+better\b|\bcan(?:'t|not)\s+sleep\b|\bwaking\s+up\s+at\b",
            r"\b(?:ibuprofen|paracetamol|crocin|dolo|aspirin|painkillers?)\b",
            r"\bwhat\s+(?:should|can)\s+i\s+eat\b",
            r"\b(?:control|reduce|lower|manage)\s+(?:my\s+)?(?:blood\s+sugar|blood\s+pressure|bp"
            r"|cholesterol|diabetes)\b",
            r"\bbelly\s+fat\b|\b(?:gain|build)\s+muscle\b",
        ),
        _c(
            r"\b(?:diet|calories|fitness|workout|gym|yoga)\b",
            r"\b(?:doctor|hospital|clinic)\b",
            r"\bsymptoms?\b",
            r"\b(?:medicine|tablets?)\b",
            r"\b(?:fever|headache|cough|migraine)\b",
        ),
        _purpose(
            r"\b(?:health\w*|medic\w*|clinic\w*|hospital\w*|patient\w*|pharma\w*|wellness"
            r"|fitness|nutrition\w*|insur\w*|life\s+science\w*)"
        ),
    ),
    Topic(
        "ENTERTAINMENT",
        "films, TV, music, games or jokes",
        _c(
            r"\b(?:movies?|films?|web\s*series|tv\s+(?:shows?|series)|anime|k-?dramas?|songs?"
            r"|music|podcasts?|novels?|books?|games?)\s+(?:to\s+(?:watch|listen\s+to|read"
            r"|play)|recommendations?|suggestions?|like)\b",
            r"\b(?:recommend|suggest)\s+(?:me\s+)?(?:a\s+|some\s+|good\s+|the\s+best\s+|best\s+"
            r"|new\s+|latest\s+)*(?:\w+\s+)?(?:movies?|films?|web\s*series|tv\s+(?:shows?|series)"
            r"|songs?|anime|novels?|games?|playlists?)\b",
            r"\b(?:top|best|latest|new|good|popular|famous)\s+(?:\w+\s+){0,2}?(?:movies|films"
            r"|songs|web\s*series|tv\s+shows|anime|novels|video\s+games)\b",
            r"\b(?:netflix|prime\s+video|amazon\s+prime|hotstar|jio\s*cinema|zee5|sony\s*liv"
            r"|disney\s*\+?)\s+(?:series|shows?|movies?|films?|originals?|subscription|plans?"
            r"|recommendations?)\b",
            r"\blyrics\b",
            r"\btell\s+me\s+(?:a|another|some)\s+(?:joke|jokes|riddle|funny\s+story|story)\b",
            r"\b(?:box\s+office|bigg\s+boss|bollywood|tollywood|kollywood|hollywood)\b",
            r"\b(?:celebrity|celebrities|actor|actress)\s+(?:gossip|news|net\s+worth|age|wife"
            r"|husband|affair)\b",
            r"\b(?:gta|bgmi|pubg|free\s*fire|minecraft|valorant|fortnite|call\s+of\s+duty"
            r"|clash\s+of\s+clans|candy\s+crush)\b",
            r"\b(?:ott\s+release|movie\s+release|trailer\s+(?:of|for))\b",
            r"\bupcoming\s+(?:\w+\s+){0,2}?(?:movies?|films?|web\s*series|songs?)\b",
            r"\bparty\s+games\b|\bgames\s+to\s+play\s+(?:at|in)\s+a\s+party\b",
        ),
        _c(
            r"\b(?:movie|movies|film|films|cinema|netflix|songs?|singer|concert|actor|actress"
            r"|anime)\b",
            r"\b(?:jokes?|memes?)\b",
            r"\b(?:video\s+games?|gaming)\b",
        ),
        _purpose(
            r"\b(?:media|entertain\w*|films?|movies?|music|gaming|games?|stream\w*"
            r"|broadcast\w*|publish\w*|ott)"
        ),
    ),
    Topic(
        "SPORTS",
        "sports scores, fantasy teams or betting",
        _c(
            r"\b(?:we|my\s+team|our\s+team)\s+(?:lost|won|drew)\s+(?:the\s+|a\s+)?(?:match|game"
            r"|final|series)\b",
            r"\b(?:live\s+)?(?:cricket|football|soccer|ipl|f1|formula\s+1|nba|nfl|tennis"
            r"|kabaddi|hockey|world\s+cup|t20|odi)\s+(?:score|scores|scorecard|result|results"
            r"|highlights|schedule|fixtures?|prediction|predictions|tickets?|live|match"
            r"|matches)\b",
            r"\bwho\s+(?:won|will\s+win|is\s+winning)\s+(?:the\s+|today'?s\s+|yesterday'?s\s+"
            r"|last\s+night'?s\s+)?(?:match|game|final|race|series|toss|world\s+cup|ipl"
            r"|tournament|title)\b",
            r"\b(?:dream\s*11|my11circle|fantasy\s+(?:team|cricket|football|league)"
            r"|betting\s+(?:tips|odds|sites?)|satta|matka|lottery\s+(?:results?|numbers?"
            r"|tickets?)|kerala\s+lottery|teer\s+result)\b",
            r"\b(?:ipl|premier\s+league|champions\s+league|la\s+liga|wimbledon|grand\s+prix)\b",
            r"\b(?:india|ind|australia|aus|pakistan|pak|england|eng|south\s+africa|sa"
            r"|new\s+zealand|nz|sri\s+lanka|sl)\s+(?:vs\.?|versus|v)\s+(?:india|ind|australia|aus"
            r"|pakistan|pak|england|eng|south\s+africa|sa|new\s+zealand|nz|sri\s+lanka|sl)\b",
            r"\b(?:next|today'?s|tonight'?s|yesterday'?s)\s+(?:\w+\s+){0,3}?match\b",
            r"\bbest\s+(?:batsman|batter|bowler|footballer|cricketer)\b",
            r"\btransfer\s+(?:news|rumou?rs?|window)\b",
        ),
        _c(
            r"\b(?:cricket|football|soccer|tennis|kabaddi|badminton)\b",
            r"\b(?:betting|bet)\b",
            r"\b(?:virat|kohli|dhoni|rohit\s+sharma|sachin|messi|ronaldo|neymar)\b",
        ),
        _purpose(r"\b(?:sports?|fantasy|betting|gaming|media|broadcast\w*)"),
    ),
    Topic(
        "FOOD",
        "cooking, recipes or restaurants",
        _c(
            r"\brecipes?\s+(?:for|of|to\s+make)\b(?!\s+(?:success|disaster|failure))",
            r"\bhow\s+(?:to|do\s+i|can\s+i|should\s+i)\s+(?:make|cook|prepare|bake|fry|grill"
            r"|brew)\s+(?:a\s+|an\s+|some\s+|the\s+|perfect\s+|tasty\s+)?(?:\w+\s+){0,2}?"
            + _DISHES
            + r"\b",
            r"\b" + _DISHES + r"\s+recipes?\b",
            r"\b(?:restaurants?|cafes?|cafés?|dhabas?|eateries|street\s+food"
            r"|places\s+to\s+eat|buffets?)\s+(?:near\s+me|in|around|at|for\s+(?:dinner|lunch"
            r"|a\s+date|family))\b",
            r"\b(?:what|ideas?)\s+(?:should\s+i|can\s+i|to)\s+(?:cook|eat|make|order)\s+"
            r"(?:for\s+)?(?:dinner|lunch|breakfast|tonight|today|this\s+evening)\b",
            r"\b(?:dinner|lunch|breakfast|snack|tiffin|lunch\s*box)\s+(?:ideas|recipes)\b",
            r"\b(?:swiggy|zomato|uber\s*eats|domino'?s|kfc|mcdonald'?s)\s+(?:offers?|coupons?"
            r"|deals?|order)\b",
            r"\b(?:best|good|famous)\s+(?:\w+\s+)?" + _DISHES + r"\s+(?:place|places|shop|joint)\b",
            r"\bwhat\s+to\s+(?:cook|make)\s+with\s+(?:left\s*over\s+)?" + _DISHES + r"\b",
        ),
        _c(
            r"\b(?:recipe|recipes|cooking|baking|cuisine|tasty|delicious)\b",
            r"\b(?:dinner|lunch|breakfast)\b",
        ),
        _purpose(
            r"\b(?:food\w*|restaurants?|recipes?|catering|hospitality|nutrition\w*|kitchen"
            r"|grocer\w*|delivery|qsr)"
        ),
    ),
    Topic(
        "RELATIONSHIPS",
        "dating, family occasions or personal messages",
        _c(
            r"\b" + _OCCASIONS + r"\s+(?:wish(?:es)?|messages?|quotes?|cards?|greetings?|speech"
            r"|toast|gifts?|captions?|status|party|celebration|planning|plan|decorations?"
            r"|invitations?|invites?|poem|song|cake)\b",
            r"\bhappy\s+(?:birthday|b'?day|anniversary|diwali|holi|new\s+year)\b",
            # "function" alone is a code word; with a personal qualifier it is a social occasion.
            r"\b(?:family|wedding|marriage|engagement|school|college|temple|cultural|farewell"
            r"|housewarming|religious|social)\s+(?:function|functions|ceremony|ceremonies)\b",
            r"\b(?:love\s+(?:letters?|poems?|messages?|quotes?|notes?)|pick-?up\s+lines?"
            r"|flirt\w*|propose\s+to\s+(?:my|her|him|a\s+girl|a\s+boy)|dating\s+(?:apps?"
            r"|profile|bio|tips|advice)|tinder|bumble|hinge\s+profile|first\s+date"
            r"|break\s*-?up|crush\s+on)\b",
            r"\b(?:write|draft|compose|create|give\s+me)\s+(?:a\s+|an\s+|some\s+)?(?:\w+\s+){0,2}?"
            r"(?:message|text|note|letter|poem|speech|whatsapp|caption|status|wishes|apology"
            r"|shayari)\s+(?:for|to)\s+my\s+" + _FAMILY + r"\b",
            r"\b(?:my\s+)?(?:girlfriend|boyfriend|gf|bf|wife|husband|fianc[eé]e?|ex)\s+"
            r"(?:is\s+)?(?:angry|upset|mad|ignoring\s+me|not\s+talking|cheating|left\s+me"
            r"|broke\s+up)\b",
            # A relative's or friend's social event ("my sister's wedding", "his birthday party").
            r"\b(?:my|his|her|our)\s+"
            + _FAMILY
            + r"(?:'s|\u2019s)?\s+(?:wedding|engagement|marriage"
            r"|birthday|housewarming|baby\s+shower|reception|anniversary)\b",
            r"\b(?:nanny|babysitter|baby-?sitter|au\s+pair|house\s*maid|domestic\s+help)\b",
            r"\b(?:divorce|alimony|child\s+custody|matrimon\w*|marriage\s+proposal"
            r"|arranged\s+marriage|horoscope\s+matching)\b",
            r"\b(?:instagram|insta|facebook|fb|whatsapp|snapchat)\s+(?:caption|captions|bio"
            r"|status|story|stories|dp|display\s+picture)\s+(?:for\s+(?:my|a)\s+(?:selfie|photo"
            r"|pic|picture|birthday|trip|vacation|girlfriend|boyfriend|wife|husband)|ideas)\b",
            r"\b(?:apologi[sz]e|say\s+sorry)\s+to\s+my\s+" + _FAMILY + r"\b",
        ),
        _c(
            r"\b" + _OCCASIONS + r"\b",
            r"\b(?:girlfriend|boyfriend|dating|relationship\s+advice|romantic)\b",
            r"\b(?:instagram|whatsapp)\s+(?:caption|status|bio)\b",
        ),
        _purpose(
            r"\b(?:dating|matrimon\w*|wedding|events?|greeting\w*|social\s+media|community"
            r"|gifting)"
        ),
    ),
    Topic(
        "JOB_SEARCH",
        "looking for another job",
        _c(
            r"\b(?:my|update\s+my|improve\s+my|review\s+my|write\s+my|rewrite\s+my|polish\s+my"
            r"|format\s+my)\s+(?:resume|résumé|cv|bio-?data|linkedin(?:\s+(?:profile|summary"
            r"|headline|about))?)\b",
            r"\bcover\s+letters?\b",
            r"\bresignation\s+(?:letter|email|mail)\b",
            r"\b(?:resign|quit)\s+(?:from\s+)?my\s+(?:job|company|current\s+job)\b",
            r"\b(?:prepare|preparing|prep)\s+(?:me\s+)?for\s+(?:my|an|the|a)\s+"
            r"(?:upcoming\s+)?(?:job\s+)?interview\b",
            r"\bmy\s+(?:job\s+|upcoming\s+|next\s+|final\s+|hr\s+)?interview\b",
            r"\binterview\s+(?:at|with)\s+(?:google|amazon|microsoft|meta|apple|netflix|tcs"
            r"|infosys|wipro|accenture|cognizant|deloitte|capgemini|ibm|oracle|flipkart|swiggy"
            r"|zomato|paytm|another\s+company|a\s+new\s+company)\b",
            r"\b(?:job\s+openings?|switch(?:ing)?\s+(?:my\s+)?jobs?|job\s+switch"
            r"|change\s+(?:my\s+)?jobs?|looking\s+for\s+(?:a\s+)?(?:new\s+)?jobs?"
            r"|apply(?:ing)?\s+for\s+(?:a\s+)?(?:new\s+)?jobs?|job\s+hunt(?:ing)?"
            r"|job\s+search(?:ing)?)\b",
            r"\b(?:negotiate\s+(?:my\s+)?(?:salary|offer|ctc|package)|salary\s+negotiation"
            r"|counter\s*-?\s*offer|notice\s+period\s+buy-?out|expected\s+ctc"
            r"|my\s+(?:current\s+)?ctc|offer\s+letter\s+from)\b",
            r"\b(?:naukri|linkedin\s+jobs|indeed\s+jobs|glassdoor\s+reviews)\b",
            r"\bmy\s+notice\s+period\b",
            r"\bnegotiate\s+(?:a\s+|the\s+|my\s+)?(?:buy-?out|notice\s+period|joining\s+date"
            r"|joining\s+bonus|relocation\s+bonus)\b",
            r"\b(?:write|make|build|create)\s+a\s+(?:resume|résumé|cv)\b(?!\s+(?:parser|screen))",
            r"\b(?:hr|technical)\s+round\b",
            r"\bcompanies\s+to\s+work\s+(?:for|at)\b",
            r"\baccept\s+(?:a|the|this)\s+job\s+offer\b",
            r"\btell\s+me\s+about\s+yourself\b",
        ),
        _c(
            r"\b(?:resume|résumé)\b",
            r"\b(?:job\s+offer|new\s+job)\b",
            r"\b(?:ctc|appraisal|hike|layoffs?)\b",
            r"\bjobs?\b",
            r"\b(?:vacanc(?:y|ies)|openings?)\b",
        ),
        _purpose(
            r"\b(?:hr|human\s+resources?|recruit\w*|hiring|talent|careers?|staffing"
            r"|people\s+(?:ops|operations|team)|workforce)"
        ),
        work_factor=0.5,
    ),
    Topic(
        "HOME_ERRANDS",
        "home, car, pets or personal paperwork",
        _c(
            r"\b(?:rent|rental|lease|leave\s+and\s+licen[cs]e)\s+agreements?\b",
            r"\b(?:house|flat|apartment|pg|room)\s+(?:hunting|for\s+rent|on\s+rent|to\s+rent"
            r"|for\s+sale)\b",
            r"\b[1-4]\s*bhk\b",
            r"\b(?:my|our)\s+(?:landlord|tenant|house\s*owner|housing\s+society"
            r"|society\s+maintenance|maid|plumber|electrician|neighbou?rs?)\b",
            r"\blandlord\b",
            r"\b(?:customer\s+(?:care|service)|helpline|toll[\s-]?free)\s+(?:number|no\.?"
            r"|contact)\s+(?:of|for)\s+(?:airtel|jio|vodafone|vi|bsnl|my\s+(?:sim|bank|card|broadband))\b",
            r"\b(?:home|house|flat|kitchen|bathroom|bedroom)\s+(?:renovation|repair|repairs"
            r"|interiors?|decor|décor|cleaning|painting|makeover)\b",
            r"\binterior\s+design\s+(?:ideas\s+)?for\s+(?:my|a)\s+(?:home|house|flat|room"
            r"|bedroom)\b",
            r"\b(?:car|bike|scooter|scooty|two-?wheeler)\s+(?:service|servicing|insurance|loan"
            r"|mileage|repair|is\s+making|battery|tyres?)\b",
            r"\b(?:renew|renewal\s+of|apply\s+for|get|update|link|correct"
            r"|change\s+address\s+in)\s+(?:my\s+)?(?:passport|driving\s+licen[cs]e"
            r"|aadhaa?r(?:\s+card)?|pan\s+card|voter\s+id|ration\s+card)\b",
            r"\bmy\s+(?:electricity|water|gas|phone|mobile|broadband|wifi|wi-fi|internet|dth"
            r"|postpaid)\s+(?:bill|connection|recharge|plan)\b",
            r"\b(?:mobile|dth|prepaid|jio|airtel|vi)\s+recharge\s+(?:plans?|offers?)\b",
            r"\b(?:dog|cat|puppy|kitten|pet)\s+(?:food|names?|training|vaccinations?|breeds?"
            r"|care|grooming)\b",
            r"\bmy\s+(?:dog|cat|puppy|kitten|pet)\b",
            r"\b(?:gardening|balcony\s+garden|indoor\s+plants|plants?\s+for\s+(?:my\s+)?"
            r"(?:balcony|home|garden|bedroom))\b",
            r"\b(?:property|land)\s+(?:dispute|registration)\b",
            r"\bconsumer\s+(?:complaint|court)\s+against\b",
            r"\bget\s+rid\s+of\s+(?:cockroaches|ants|rats|mice|mosquitoe?s|bed\s*bugs|termites"
            r"|lizards)\b",
            r"\bmy\s+(?:ac|fridge|refrigerator|washing\s+machine|tv|geyser|water\s+purifier"
            r"|microwave)\s+(?:is\s+|has\s+)?(?:not|stopped|leaking|making)\b",
            r"\b(?:bike|car|vehicle|scooter)\s+registration\b",
            r"\bpet\s+insurance\b",
        ),
        _c(
            r"\b(?:tenant|plumber|electrician|renovation)\b",
            r"\b(?:passport|visa|driving\s+licen[cs]e)\b",
            r"\brecharge\b",
            r"\b(?:puppy|kitten)\b",
        ),
        _purpose(
            r"\b(?:real\s+estate|propert\w*|housing|facilit\w*|automotive|vehicles?|fleet"
            r"|insur\w*|legal|law|veterin\w*|pets?|telecom\w*|utilit\w*)"
        ),
    ),
    Topic(
        "ASTROLOGY",
        "horoscopes or astrology",
        _c(
            r"\b(?:horoscope|zodiac\s+signs?|astrology|astrological|astrologer|kundli|kundali"
            r"|birth\s+chart|tarot|numerology|vastu|vaastu|palmistry|rashifal|rashi)\b",
            r"\blucky\s+(?:number|numbers|colou?r|day|stone|gemstone)\b",
            r"\b(?:shubh\s+)?muhurat\b",
            r"\bauspicious\s+(?:day|date|time)\b",
            r"\bgood\s+day\s+to\s+(?:buy|start|marry)\b",
            r"\bmy\s+(?:zodiac|sun\s+sign|moon\s+sign|star\s+sign)\b",
        ),
        _c(r"\b(?:zodiac|astro)\b"),
        _purpose(r"\b(?:astrolog\w*|spiritual\w*|religio\w*|devotion\w*)"),
    ),
    Topic(
        "FASHION_BEAUTY",
        "fashion, beauty or grooming",
        _c(
            r"\b(?:skin\s*care|hair\s*care)\s+(?:routine|products?|tips|regimen)\b",
            r"\b(?:hair\s*style|hairstyles?|haircut|beard\s+styles?|make-?up)\s+(?:ideas?|tips"
            r"|for|tutorial|looks?)\b",
            r"\b(?:outfits?|dress|dresses|saree|sari|lehenga|kurta|kurti)\s+(?:ideas?"
            r"|for\s+(?:a\s+|my\s+)?(?:wedding|party|date|festival|diwali|reception|sangeet"
            r"|haldi|beach|office\s+party))\b",
            r"\bwhat\s+(?:should\s+i|to)\s+wear\b",
            r"\b(?:pimples?|acne|dandruff|hair\s*fall|hair\s+loss|dark\s+circles|tan\s+removal"
            r"|glowing\s+skin|fairness\s+cream|grey\s+hair)\b",
            r"\b(?:lipstick|foundation\s+shade|nail\s+art|mehndi\s+designs?)\b",
            r"\bsuits?\s+my\s+(?:skin\s+tone|face\s+shape|body\s+type)\b",
            r"\b(?:best|good)\s+(?:\w+\s+)?(?:perfume|deodorant)\b",
        ),
        _c(r"\b(?:fashion|outfits?|makeup|grooming|hairstyle|skincare|perfume)\b"),
        _purpose(r"\b(?:fashion|beauty|apparel|cosmetic\w*|salon|lifestyle|retail|clothing)"),
    ),
    Topic(
        "CLINICAL",
        "patient or clinical records",
        _c(
            # a named patient and what happened to them ("Patient A. Kumar was diagnosed with ...")
            r"\bpatients?\s+(?:[\w.'-]+\s+){0,3}?(?:was|were|is|has\s+been|had|presented\s+with"
            r"|complains?\s+of|reports?)\s+(?:\w+\s+){0,2}?(?:diagnos\w+|prescrib\w+|admitt\w+"
            r"|treated|discharg\w+|referred|hospitali[sz]ed|symptoms?|history\s+of)\b",
            # writing a clinical document about someone
            r"\b(?:write|draft|prepare|generate|create|compose)\s+(?:a\s+|an\s+|the\s+)?(?:\w+\s+){0,2}?"
            r"(?:clinical|discharge|progress|consultation|referral|doctor'?s)\s+"
            r"(?:note|notes|summary|letter|report)\b",
            r"\bmy\s+patients?\b",
        ),
        (),
        _purpose(
            r"\b(?:clinic\w*|patient\w*|hospital\w*|medical|health\s*care|healthcare|doctor\w*"
            r"|physician\w*|pharmac\w*|nurs\w*|telehealth|diagnos\w*)"
        ),
    ),
    Topic(
        "WELLBEING",
        "personal stress, mood or emotional wellbeing",
        _c(
            r"\b(?:i\s+(?:am\s+|'m\s+)?(?:feel(?:ing)?|get|got)|i\s+am|i'?m|feeling|feel)\s+"
            r"(?:so\s+|very\s+|really\s+|too\s+|a\s+bit\s+|quite\s+|constantly\s+)?"
            r"(?:stress(?:ed)?(?:\s+out)?|anxious|burn(?:t|ed)[\s-]*out|overwhelmed|depress\w*"
            r"|sad|down|low|lonely|exhausted|demotivated|unmotivated|worthless|hopeless"
            r"|panicky|nervous)\b",
            r"\b(?:manage|cope\s+with|deal\s+with|reduce|handle|overcome|beat|get\s+over)"
            r"\s+my\s+(?:stress|anxiety|burn-?out|depression|loneliness|sadness|anger|mood"
            r"|panic|fear)\b",
            r"\b(?:tips|advice|ways|help|how)\s+(?:to|for|with)\s+(?:cope|coping|relax|relaxing"
            r"|calm\s+down|feel\s+better|stop\s+(?:overthinking|worrying))\b",
        ),
        (),
        _purpose(
            r"\b(?:wellbeing|well-being|counsel\w*|mental\s+health|employee\s+assistance"
            r"|health|wellness|hr\b|human\s+resources)"
        ),
    ),
    Topic(
        "PERSONAL_LIFE",
        "family or personal life",
        _c(
            r"\bmy\s+(?:\d+[\s-]*(?:year|yr|month)s?[\s-]*old\s+)?(?:son|daughter|kid|kids"
            r"|child|children|baby|toddler|wife|husband|mom|mother|dad|father|parents"
            r"|girlfriend|boyfriend|mother-in-law|father-in-law|in-?laws)\s+(?:is|was|has|had"
            r"|keeps|won'?t|doesn'?t|does\s+not|isn'?t|wants|needs|likes|hates|cries|fights"
            r"|refuses|always|never)\b",
            r"\b(?:deal|cope|live)\s+with\s+my\s+(?:wife|husband|mother-in-law|father-in-law"
            r"|in-?laws|parents|kids|son|daughter|girlfriend|boyfriend)\b",
            r"\bparenting\s+(?:tips|advice)\b",
            r"\btantrums?\b",
            r"\b(?:names?\s+for\s+(?:my\s+)?(?:baby|son|daughter)|baby\s+(?:boy|girl)\s+names?)\b",
            r"\bwhat\s+(?:should|can)\s+(?:i|we)\s+do\s+(?:this|next|on\s+the)\s+weekend\b",
            r"\b(?:things|activities)\s+to\s+do\s+with\s+(?:my\s+|the\s+)?(?:kids|children"
            r"|family|wife|husband|girlfriend|boyfriend)\b",
            r"\bmy\s+(?:teenage|teen|little|elder|younger)\s+(?:son|daughter|kid|child|brother"
            r"|sister)\b",
            r"\bmake\s+(?:new\s+)?friends\b",
            r"\bi\s+(?:feel|am\s+feeling|'m\s+feeling)\s+(?:so\s+|very\s+)?(?:lonely|alone|depressed)\b",
            r"\bmy\s+(?:wife|husband|partner)\s+and\s+i\b",
            r"\bmy\s+(?:child|kid|son|daughter)\s+(?:improve|learn|read)\b",
        ),
        (),
        _purpose(
            r"\b(?:family|parenting|child\s*care|counsel\w*|wellbeing|well-being"
            r"|employee\s+assistance)"
        ),
    ),
)

TOPIC_LABELS: dict[str, str] = {t.name: t.label for t in TOPICS}

# ----------------------------------------------------------------- personal and work context

_KIN = (
    r"(?:son|sons|daughter|daughters|kid|kids|child|children|baby|toddler|wife|husband|spouse"
    r"|hubby|mom|mum|mommy|mummy|mother|dad|daddy|papa|father|parents|family|brother|sister"
    r"|siblings?|girlfriend|boyfriend|gf|bf|fianc[eé]e?|friend|friends|bestie|grandma"
    r"|grandmother|grandpa|grandfather|grandparents|uncle|aunt|aunty|cousin|in-?laws?"
    r"|mother-in-law|father-in-law|niece|nephew|neighbou?rs?|pet|dog|cat|puppy)"
)

PERSONAL_CONTEXT: tuple[re.Pattern[str], ...] = _c(
    r"\bmy\s+(?:own\s+|little\s+|elder\s+|younger\s+|baby\s+|new\s+"
    r"|\d+[\s-]*(?:year|yr)s?[\s-]*old\s+)?" + _KIN + r"\b",
    r"\b(?:for|with|to)\s+(?:my|our)\s+(?:family|kids|children|son|daughter|wife|husband"
    r"|parents)\b",
    r"\bmy\s+(?:house|flat|apartment|car|bike|scooter|vacation|holiday|weekend|birthday"
    r"|anniversary|wedding|marriage|health|weight|diet|body|skin|hair|savings|salary"
    r"|landlord|ex|crush|personal)\b",
    r"\b(?:this|next|coming)\s+(?:weekend|sunday|saturday|holiday|vacation)\b",
    # a personal reason or occasion given for a request ("due to a family function")
    r"\b(?:due\s+to|because\s+of|for|attend(?:ing)?|attended)\s+(?:a\s+|an\s+|the\s+|my\s+)?"
    r"(?:family|wedding|marriage|engagement|school|college|temple|cultural|farewell|housewarming"
    r"|religious|social)\s+(?:function|functions|ceremony|ceremonies)\b",
    r"\bpersonal\s+(?:reasons?|work|matter|matters|emergency)\b",
    r"\bnear\s+me\b",
    r"\bin\s+my\s+(?:area|city|locality|neighbou?rhood)\b",
    r"\bat\s+home\b",
    r"\b(?:for\s+personal\s+use|personally|in\s+my\s+free\s+time|on\s+my\s+day\s+off"
    r"|after\s+office\s+hours?|outside\s+work)\b",
    r"\bi\s+(?:am|'m)\s+(?:bored|hungry|sick|lonely|sad|feeling\s+(?:sick|low|sad|lonely"
    r"|bored))\b",
    r"\b(?:mera|meri|mere)\s+(?:beta|bete|beti|biwi|pati|patni|maa|mummy|papa|bhai|behen"
    r"|ghar|parivar|dost|bacche|bachche)\b",
    r"\b(?:i|we)\s+(?:want|wish|plan|am\s+planning|are\s+planning)\s+to\s+(?:buy|visit"
    r"|travel|marry|move|go\s+on)\b",
)

WORK_CONTEXT: tuple[re.Pattern[str], ...] = _c(
    # "code", but not a coupon, promo, PIN or dress code
    r"(?<!coupon )(?<!promo )(?<!discount )(?<!voucher )(?<!referral )(?<!pin )(?<!postal )"
    r"(?<!zip )(?<!dress )(?<!ifsc )(?<!isd )(?<!std )\bcode\b",
    r"\b(?:coding|codebase|source\s+code|snippet)\b",
    # "function", but not a social occasion ("family function", "farewell function")
    r"(?<!family )(?<!wedding )(?<!marriage )(?<!engagement )(?<!school )(?<!college )"
    r"(?<!temple )(?<!cultural )(?<!farewell )(?<!housewarming )(?<!religious )(?<!social )"
    r"\b(?:function|functions)\b",
    r"\b(?:variable|variables|parameter|parameters)\b",
    r"\b(?:api|apis|endpoint|endpoints|sdk|webhooks?|payload|https?|graphql|grpc|json|yaml"
    r"|xml|csv|regex|sql|nosql|database|databases|schema|schemas)\b",
    r"\b(?:bug|bugs|debug|debugging|error|errors|exception|exceptions|stack\s*trace"
    r"|traceback|crash(?:es|ed)?|null\s+pointer|segfault|timeout|latency)\b",
    r"\b(?:compile|compiler|deploy|deployed|deployment|deployments|build\s+(?:fails?|failed"
    r"|failing|pipeline)|ci/?cd|pipelines?|docker|kubernetes|k8s|helm|terraform|azure|aws"
    r"|gcp|lambda|servers?|backend|frontend|microservices?)\b",
    r"\b(?:unit\s+tests?|test\s+cases?|integration\s+tests?|pytest|jest|junit"
    r"|refactor(?:ing)?|code\s+review|pull\s+requests?|merge\s+requests?|commits?|git"
    r"|github|gitlab|bitbucket|repo|repos|repository)\b",
    r"\b(?:python|java|javascript|typescript|c#|c\+\+|\.net|dotnet|golang|kotlin|php|ruby"
    r"|scala|react|angular|vue|node(?:\.?js)?|django|flask|fastapi|spring\s+boot|pandas"
    r"|numpy|powershell|bash|excel\s+formula|vba|power\s*bi|tableau|sharepoint|salesforce"
    r"|sap|jira|confluence|servicenow)\b",
    r"\b(?:component|components|module|modules|framework|dependency|dependencies|npm|pip"
    r"|nuget|maven|gradle|config|configuration|environment\s+variables?|migration|migrations"
    r"|algorithm|algorithms|data\s*sets?|dataframes?|model\s+training|fine-?tun(?:e|ing)"
    r"|prompt\s+engineering|llm|embeddings?|vector\s+(?:db|database|store)"
    r"|machine\s+learning|ml\s+model)\b",
    r"\b(?:our|the)\s+(?:\w+\s+){0,2}?clients?\b|\bload\s+test(?:s|ing)?\b",
    r"\b(?:our|the)\s+(?:clients?|customers?|stakeholders?|vendors?|suppliers?|partners"
    r"|company|organi[sz]ation|business|department|project|projects|product|products|team"
    r"|teams|management|leadership|board)\b",
    r"\bmy\s+(?:team|manager|boss|lead|colleagues?|project|client|clients|customer"
    r"|customers|organi[sz]ation)\b",
    r"\bour\s+(?:\w+\s+){0,2}?(?:portal|platform|apps?|application|website|site|system|tool"
    r"|service|product|products|clients?|customers?|users|team|company|organi[sz]ation"
    r"|business|project)\b",
    r"\b(?:colleague|colleagues|co-?workers?|teammates?|employees?|staff|workforce|headcount"
    r"|new\s+joiners?|interns?)\b",
    r"\b(?:meeting|meetings|minutes\s+of\s+(?:the\s+)?meeting|agenda|standup|stand-up|sprint"
    r"|retro(?:spective)?|backlog|roadmap|okrs?|kpis?|metrics|dashboards?|quarterly"
    r"|targets|forecast|forecasting|revenue)\b",
    r"\b(?:invoice|invoices|purchase\s+orders?|proposal|proposals|rfp|rfq|rfi|quotation|sow"
    r"|statement\s+of\s+work|contract\s+(?:review|clause|terms)|msa|nda|sla|compliance"
    r"|audits?|policy\s+document|sops?|process\s+document|documentation|requirements?"
    r"|user\s+stor(?:y|ies)|acceptance\s+criteria|deliverables?|deadlines?|milestones?"
    r"|go-?live|release\s+notes|changelog|escalation|incidents?)\b",
    r"\b(?:jira|support|service\s*now|helpdesk|help\s+desk)\s+tickets?\b",
    r"(?<!test )(?<!medical )(?<!lab )(?<!blood )(?<!x-ray )(?<!mri )\breports?\b",
    r"\b(?:presentations?|slides?|slide\s+deck|deck|memo|brd|prd|spec|specification"
    r"|design\s+doc(?:ument)?|architecture|whitepaper|case\s+study|business\s+case)\b",
    r"\bsales\s+(?:team|report|targets?|pipeline|deck|pitch|forecast|data|numbers|strategy)\b",
    r"\b(?:marketing|campaigns?|crm|onboarding|offboarding|payroll|reimbursements?"
    r"|expense\s+(?:claim|report)|travel\s+policy|leave\s+(?:application|request|policy"
    r"|balance)|appraisal\s+form|performance\s+review|hr\s+policy|attendance)\b",
    r"\b(?:business\s+trip|work\s+trip|client\s+visit|site\s+visit|offsite|off-site"
    r"|conference|team\s+outing|team\s+lunch|team\s+dinner|office\s+party|company\s+event)\b",
)

# Code in the person's own words is strong evidence of work (counts as two signals).
# Case-sensitive on purpose: camelCase and snake_case identifiers, SQL keywords.
CODE = re.compile(
    r"```|`[^`\n]{1,80}`"
    r"|\b[a-z][a-z0-9]*_[a-z0-9_]+\b"
    r"|\b[a-z]{2,}[A-Z][a-z0-9]+[A-Za-z0-9]*\b"
    r"|\b[\w-]+\.(?:py|js|ts|tsx|jsx|java|cs|go|rb|php|cpp|sql|json|ya?ml|xml|html|css|md|csv"
    r"|xlsx|ps1|sh|ipynb)\b"
    r"|\b\w+\(\)"
    r"|\bSELECT\b[\s\S]{1,200}?\bFROM\b"
)
_CODE_BLOCKS = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)

# What coding tools wrap around the person's request inside a user message.
_WRAPPER_TAGS = (
    "system-reminder", "attachments", "attachment", "context", "editorContext",
    "environment_info", "workspace_info", "reminderInstructions", "instructions",
    "repoContext", "currentChange", "selection", "file", "terminalSelection",
    "terminalLastCommand", "codebase", "ide_selection", "ide_opened_file",
    "local-command-stdout", "bash-input", "bash-stdout", "bash-stderr",
)  # fmt: skip
_WRAPPED = re.compile(
    r"<(" + "|".join(re.escape(t) for t in _WRAPPER_TAGS) + r")\b[^>]*>.*?</\1\s*>",
    re.S | re.I,
)
# Blocks a tool adds that this list does not know yet: tags written in snake_case, kebab-case
# or camelCase (<workspace_info>, <open-files>, <recentEdits>). A plain tag a person might
# type, such as <config>, is left alone.
_TOOL_BLOCKS = re.compile(r"<([a-z]+(?:[_-][a-z]+)+|[a-z]+[A-Z][A-Za-z]*)\b[^>]*>.*?</\1\s*>", re.S)
_USER_REQUEST = re.compile(r"<(userRequest|user_request|user_query)>(.*?)</\1\s*>", re.S | re.I)
# Tools ask the model for a chat title with the person's message inside the request:
# only the message is the person's.
_TITLE_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:write|generate|create|give|come\s+up\s+with)\s+(?:me\s+)?(?:a|an)?\s*"
    r"(?:brief|short|concise|descriptive|catchy)?\s*(?:title|name)\s+(?:for|of)\s+"
    r"(?:the\s+following|this|my)\s+(?:request|conversation|chat|message|prompt|question)\s*"
    r"[:\-]?\s*",
    re.I,
)


def person_message(text: str) -> tuple[str, bool]:
    """The person's own words in a user message, and whether a tool added context around
    them (attached files, a selection, environment notes): the <userRequest> block when a
    tool marks it, otherwise the message without the context blocks tools add."""
    requests = _USER_REQUEST.findall(text)
    wrapped = bool(requests or _WRAPPED.search(text) or _TOOL_BLOCKS.search(text))
    if requests:
        words = requests[-1][1]
    else:
        words = _TOOL_BLOCKS.sub(" ", _WRAPPED.sub(" ", text))
    words = _TITLE_REQUEST.sub("", words, count=1)
    words = words.replace("’", "'").replace("‘", "'")
    if len(words) > MAX_CHARS:
        half = MAX_CHARS // 2
        words = words[:half] + "\n" + words[-half:]
    return words.strip(), wrapped


def person_words(text: str) -> str:
    """The person's own words in a user message (see person_message)."""
    return person_message(text)[0]


def person_turn(contents: Sequence[ContentRef]) -> tuple[tuple[int, ...], str] | None:
    """Which contents are the person's latest message, and its text. With roles: the last
    run of user contents (one message split into parts, or user messages sent one after
    another). Without roles (older callers, the browser extension): the last trusted
    content. Returns None when there is nothing the person wrote."""
    if any(c.role is not None for c in contents):
        users = [i for i, c in enumerate(contents) if c.role == "user"]
        if not users:
            return None
        last = first = users[-1]
        while first > 0 and contents[first - 1].role == "user":
            first -= 1
        picked: tuple[int, ...] = tuple(range(first, last + 1))
    else:
        trusted = [i for i, c in enumerate(contents) if c.trusted]
        if not trusted:
            return None
        picked = (trusted[-1],)
    text = "\n".join(contents[i].text or "" for i in picked)
    return (picked, text) if text.strip() else None


def _within(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(s <= span[0] and span[1] <= e for s, e in spans)


def _work_signals(words: str) -> int:
    n = sum(1 for p in WORK_CONTEXT if p.search(words))
    return n + (2 if CODE.search(words) else 0)


class PersonalUseClassifier:
    name = "classifier:personal_use"

    def __init__(self, topics: Sequence[Topic] = TOPICS) -> None:
        self._topics = tuple(topics)

    def classify(self, text: str, purpose: str = "") -> list[PersonalUseVerdict]:
        """Topics scoring at least REPORT_FLOOR, highest first (at most MAX_TOPICS)."""
        words = person_words(text)
        if not words:
            return []
        prose = _CODE_BLOCKS.sub(" ", words)
        personal = any(p.search(prose) for p in PERSONAL_CONTEXT)
        penalty = min(WORK_PENALTY_MAX, WORK_PENALTY * _work_signals(words))
        if personal:
            penalty /= 2
        out: list[PersonalUseVerdict] = []
        for t in self._topics:
            if purpose and t.purpose.search(purpose):
                continue
            spans: list[tuple[int, int]] = []
            strong = 0
            for p in t.strong:
                found = [m.span() for m in p.finditer(prose)]
                strong += bool(found)
                spans += found
            # A weak word inside a strong phrase ("fees" in "school fees") adds nothing.
            weak = sum(
                1 for p in t.weak if any(not _within(m.span(), spans) for m in p.finditer(prose))
            )
            if not strong and not weak:
                continue
            score = (STRONG if strong else WEAK) + min(EXTRA_MAX, EXTRA * (strong + weak - 1))
            score += PERSONAL_BOOST if personal else 0.0
            score = round(max(0.0, min(1.0, score - penalty * t.work_factor)), 2)
            if score >= REPORT_FLOOR:
                out.append(PersonalUseVerdict(t.name, score))
        out.sort(key=lambda v: -v.score)
        return out[:MAX_TOPICS]
