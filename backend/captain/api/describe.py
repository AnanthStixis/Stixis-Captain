"""Plain-language descriptions of evidence events, for people who are not engineers.

Every event shown on the dashboard (Activity, Audit, request detail, CSV exports) gets:
- `headline`: one sentence saying what happened ("ravi@corp's request to claude-sonnet was
  blocked."),
- `outcome` + `outcome_tone`: a short result word and a colour (Allowed, Blocked, ...),
- `why`: the reason in everyday words (None when there is nothing to explain),
- `category`: what kind of thing it was (AI request, Tool use, Cost, Settings change, ...),
- `who`: the person, application or agent, as a reader would say it.
The raw codes stay available as "technical details"; nothing here changes the evidence.

Every EventType and ReasonCode has wording; a test enumerates both, so a new code cannot
reach the dashboard without it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from captain.core.guardrails import reliability
from captain.core.guardrails.personal_use import TOPIC_LABELS
from captain.core.models import EventType, ReasonCode

REASONS: dict[str, str] = {
    ReasonCode.ALLOWED: "Allowed by the rules for this AI system.",
    ReasonCode.AUTH_INVALID: "The Captain key was missing, wrong or unknown.",
    ReasonCode.KEY_REVOKED: "The Captain key has been revoked or has expired.",
    ReasonCode.KILL_SWITCH_ACTIVE: "An emergency stop (kill switch) is switched on.",
    ReasonCode.CONTEXT_UNRESOLVED: (
        "Captain could not tell which AI system or project this belongs to "
        "(the system may have been retired)."
    ),
    ReasonCode.MODEL_NOT_ALLOWED: "This AI model is not approved for this system.",
    ReasonCode.TOOL_NOT_ALLOWED: "This tool is not approved for this system.",
    ReasonCode.ATTRIBUTE_RULE_BLOCKED: "An attribute rule stops this person, AI system or "
    "request (for example a department or data classification rule).",
    ReasonCode.TOOL_ARGUMENTS_INVALID: "The tool was called with input that does not match "
    "what the tool accepts.",
    ReasonCode.BUDGET_EXHAUSTED: "The spending limit (budget) has been reached.",
    ReasonCode.BUDGET_NOT_CONFIGURED: "No budget covers this system, so spending is not "
    "allowed yet.",
    ReasonCode.RATE_LIMITED: "Too many requests in a short time.",
    ReasonCode.PII_REDACTED: "The AI only saw placeholders, never the real personal details.",
    ReasonCode.SECRET_REDACTED: "The AI only saw placeholders, never the real key or password.",
    ReasonCode.INJECTION_DETECTED: "The text looked like an attempt to trick the AI into "
    "ignoring its rules (prompt injection).",
    ReasonCode.TOOL_NOT_REGISTERED: "This tool is not registered in Captain.",
    ReasonCode.MODEL_NOT_REGISTERED: "This AI model is not registered in Captain.",
    ReasonCode.MODEL_NOT_PRICED: "This AI model has no price set, so its cost cannot be "
    "controlled.",
    ReasonCode.NO_ROUTE: "No AI provider is set up for this model.",
    ReasonCode.PROVIDER_ERROR: "The AI provider failed or could not be reached.",
    ReasonCode.OUTPUT_BLOCKED: "The AI's answer contained something that is not allowed, "
    "so it was stopped.",
    ReasonCode.SECRET_DETECTED: "A secret (such as a password or access key) was found in "
    "the text.",
    ReasonCode.PERSONAL_USE_DETECTED: "The request looked like personal use, and company "
    "AI is for work only.",
    ReasonCode.NOT_WORK_RELATED_BLOCKED: "The request did not look like company work, and "
    "company AI is for work only.",
    ReasonCode.NON_TECHNICAL_BLOCKED: "The request was not about coding or technology, "
    "and only technical use was allowed.",
    ReasonCode.APPROVAL_REQUIRED: "This action needs a person's approval first.",
    ReasonCode.CONTENT_TOO_LARGE: "The request was too large.",
    ReasonCode.CONTROL_UNAVAILABLE: "This system's risk level needs a safety check that is "
    "not set up or not working right now, so Captain blocks rather than guess.",
    ReasonCode.CONTROL_UNAVAILABLE_FAIL_OPEN: "A safety check could not run. This lower-risk "
    "system was allowed to continue, and that was recorded.",
    ReasonCode.OBSERVED_ONLY: "Reported after the fact; Captain did not control it.",
    ReasonCode.PURPOSE_PERSONAL_USE: "The message looked like personal use. Company AI "
    "access is for work only.",
    ReasonCode.PURPOSE_UNCLEAR: "It was not clear the message was company work, and this "
    "system does not let that through, so it was not sent.",
}

# Result word and colour (Mantine colour names) for the dashboard.
OUTCOMES: dict[str, tuple[str, str]] = {
    "allowed": ("Allowed", "green"),
    "hidden": ("Allowed, data hidden", "teal"),
    "blocked": ("Blocked", "red"),
    "waiting": ("Waiting for approval", "yellow"),
    "recorded": ("Recorded only", "gray"),
    "bypass": ("Possible bypass", "orange"),
    "charged": ("Charged", "blue"),
    "returned": ("Not charged", "gray"),
    "ran": ("Done", "green"),
    "change": ("Settings change", "violet"),
    "alert": ("Alert", "orange"),
    "approved": ("Approved", "green"),
    "rejected": ("Rejected", "red"),
    "expired": ("Expired", "gray"),
    "scored": ("Scored", "blue"),
    "low_score": ("Low score", "orange"),
    "flagged": ("Worth a check", "orange"),
    "failed": ("Failed", "red"),
    "erased": ("Erased", "violet"),
    "viewed": ("Viewed", "violet"),
    "connected": ("Connected", "green"),
    "attention": ("Needs attention", "orange"),
}

# Wording per event type; only the category, the rest is built in describe().
CATEGORIES: dict[str, str] = {
    EventType.CALL_ALLOWED: "AI request",
    EventType.CALL_REFUSED: "AI request",
    EventType.CALL_MASKED: "AI request",
    EventType.CALL_OBSERVED: "Seen outside Captain",
    EventType.USAGE_SETTLED: "Cost",
    EventType.USAGE_RELEASED: "Cost",
    EventType.TOOL_HELD: "Tool use",
    EventType.TOOL_EXECUTED: "Tool use",
    EventType.APPROVAL_DECIDED: "Approval",
    EventType.APPROVAL_ESCALATED: "Approval",
    EventType.BUDGET_OVERRIDE: "Settings change",
    EventType.POLICY_CHANGED: "Settings change",
    EventType.KEY_ISSUED: "Settings change",
    EventType.KEY_REVOKED: "Settings change",
    EventType.KEY_ROTATED: "Settings change",
    EventType.KILL_SWITCH: "Emergency stop",
    EventType.REGISTER_CHANGED: "Settings change",
    EventType.BUDGET_DEFINED: "Settings change",
    EventType.REGISTRY_CHANGED: "Settings change",
    EventType.ALERT_RAISED: "Alert",
    EventType.EVALUATION_SCORED: "Answer quality",
    EventType.EVALUATION_FAILED: "Answer quality",
    EventType.ANSWER_FLAGGED: "Answer quality",
    EventType.SUBJECT_ERASED: "Privacy",
    EventType.INPUT_VIEWED: "Privacy",
    EventType.AIKEY_CHANGED: "Settings change",
    EventType.COMPANY_CHANGED: "Companies",
    "user.changed": "Users",
    "org.changed": "Company settings",
    "invite.created": "Users",
    "invite.redeemed": "Users",
    EventType.IDE_REPORTED: "Connected tools",
}

EDITOR_NAMES = {"vscode": "VS Code", "vscode-insiders": "VS Code Insiders", "cursor": "Cursor",
                "windsurf": "Windsurf", "vscodium": "VSCodium"}  # fmt: skip
# Setup problems the editor extension reports (ide.reported), in words.
IDE_PROBLEMS = {
    "plain_http": "It may send the Captain key over plain http to another computer, so the key "
    "is not encrypted on the way.",
    "project_mismatch": "The open folder is marked for a different project than the person's "
    "key, so AI use there is charged to the key's project.",
    "application_mismatch": "The open folder is marked for a different application than the "
    "person's key.",
    "environment_mismatch": "The open folder is marked for a different environment than the "
    "person's key.",
}

# What the guardrails found, in words (detector entity -> phrase).
FOUND: dict[str, str] = {
    "EMAIL_ADDRESS": "an email address",
    "PHONE_NUMBER": "a phone number",
    "CREDIT_CARD": "a card number",
    "CVV": "a card security code",
    "IBAN_CODE": "a bank account number",
    "IP_ADDRESS": "an IP address",
    "PERSON": "a person's name",
    "LOCATION": "a location",
    "US_SSN": "a social security number",
    "IN_AADHAAR": "an Aadhaar number",
    "IN_PAN": "a PAN number",
    "PASSPORT": "a passport number",
    "PASSWORD": "a password",
    "prompt_injection": "a prompt-injection attempt",
}

SCOPES: dict[str, str] = {
    "org": "the whole organisation",
    "team": "team",
    "cost_centre": "cost centre",
    "project": "project",
    "app": "application",
    "principal": "person",
    "key": "key",
    "model": "model",
    "tool": "tool",
}


# Risk tiers as the AI Register page names them.
TIER_NAMES: dict[str, str] = {
    "TIER_1": "Critical", "TIER_2": "High", "TIER_3": "Medium", "TIER_4": "Low",
}  # fmt: skip


def _stop_target(scope: Any, target: Any) -> str:
    """Kill switch scope in words: channel API -> "the API channel"."""
    s, t = str(scope or ""), str(target or "")
    if s == "channel":
        return f"the {t} channel"
    if s in ("register", "system"):
        return f"the AI system {t}"
    if s == "principal":
        return who_label(t)
    if s == "org":
        return "the whole organisation"
    names = {"application": "the application", "model": "the AI model", "tool": "the tool",
             "mcp_server": "the tool server", "key": "the Captain key"}  # fmt: skip
    return f"{names.get(s, SCOPES.get(s, s))} {t}".strip()


def money(micros: int | None) -> str:
    """Captain money is in millionths of a dollar."""
    if micros is None:
        return ""
    usd = micros / 1_000_000
    return f"${usd:,.4f}" if usd < 0.01 else f"${usd:,.2f}"


GENERIC_WHO = ("someone not identified", "an unrecognised user")
APP_NAMES = {"chatgpt": "ChatGPT", "claude": "Claude Desktop", "cursor": "Cursor",
             "vscode": "VS Code"}  # fmt: skip


def who_label(principal: Any) -> str:
    """As used inside a sentence (generic phrases in lower case). An application's key
    (`app:sumotest`) reads "the sumotest app", never the raw id."""
    p = str(principal or "")
    if not p or p in ("unattributed", "None"):
        return GENERIC_WHO[0]
    if p.startswith("vendor-unmapped:"):
        return GENERIC_WHO[1]
    if p == "captain":
        return "Captain"
    if p.startswith("app:") and len(p) > 4:
        return f"the {p[4:]} app"
    return p


def who_column(principal: Any) -> str:
    """For the Who column: "sumotest (app)", "Someone not identified", or the person."""
    p = str(principal or "")
    if p.startswith("app:") and len(p) > 4:
        return f"{p[4:]} (app)"
    w = who_label(principal)
    return _cap(w) if w in GENERIC_WHO else w


def _cap(s: str) -> str:
    """Capitalise a sentence that starts with a phrase ("the sumotest app", "someone ..."),
    but leave a person's id (ravi@corp.example) as written."""
    if s.startswith(("the ", *GENERIC_WHO)):
        return s[0].upper() + s[1:]
    return s


def scope_label(scope: Any) -> str:
    """`principal:ravi` -> "person ravi"; `ptool:ravi:jira.x` -> "person ravi using tool jira.x"."""
    s = str(scope or "")
    kind, sep, rest = s.partition(":")
    if not sep:
        return s
    if kind == "ptool":
        person, _, tool = rest.partition(":")
        return f"person {person} using tool {tool}"
    if kind == "org":
        return "the whole organisation"
    return f"{SCOPES.get(kind, kind)} {rest}"


def _joined(words: list[str]) -> str | None:
    if not words:
        return None
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def personal_topics(detected: Any) -> str | None:
    """`PERSONAL_USE:TRAVEL x1` -> "a holiday or leisure trip"."""
    words: list[str] = []
    for part in str(detected or "").split(","):
        kind, _, entity = part.strip().split(" ")[0].partition(":")
        if kind != "PERSONAL_USE":
            continue
        word = TOPIC_LABELS.get(entity, "a personal matter")
        if word not in words:
            words.append(word)
    return "; ".join(words) or None


def _personal_reason(detected: Any) -> str:
    topics = personal_topics(detected)
    return "it looked like personal use" + (f" ({topics})" if topics else "")


NOT_WORK_REASON = "it did not look like company work"
LEGACY_NOT_TECHNICAL_REASON = "it was not about coding or technology"  # 0.3.0 evidence


# Why something was stopped, in a few words, for the Activity table.
SHORT_REFUSAL: dict[str, str] = {
    ReasonCode.AUTH_INVALID: "the key is not valid",
    ReasonCode.KEY_REVOKED: "the key was revoked",
    ReasonCode.KILL_SWITCH_ACTIVE: "the kill switch is on",
    ReasonCode.MODEL_NOT_ALLOWED: "this model is not approved",
    ReasonCode.MODEL_NOT_REGISTERED: "this model is not registered",
    ReasonCode.MODEL_NOT_PRICED: "this model has no price set",
    ReasonCode.TOOL_NOT_ALLOWED: "this tool is not allowed",
    ReasonCode.ATTRIBUTE_RULE_BLOCKED: "an attribute rule stops it",
    ReasonCode.TOOL_NOT_REGISTERED: "this tool is not registered",
    ReasonCode.TOOL_ARGUMENTS_INVALID: "the tool request was not valid",
    ReasonCode.BUDGET_EXHAUSTED: "the budget is used up",
    ReasonCode.BUDGET_NOT_CONFIGURED: "no budget is set",
    ReasonCode.RATE_LIMITED: "too many requests",
    ReasonCode.INJECTION_DETECTED: "it looked like prompt injection",
    ReasonCode.CONTENT_TOO_LARGE: "it was too large",
    ReasonCode.NO_ROUTE: "no AI provider is set up for this model",
    ReasonCode.CONTROL_UNAVAILABLE: "a safety check is not available",
}


def _entities(detected: Any) -> list[str]:
    """The kinds found in the text. What the request was about is worded separately."""
    out: list[str] = []
    for part in str(detected or "").split(","):
        key = part.strip().split(" ")[0]
        entity = key.split(":")[-1]
        if entity and not key.startswith(("PERSONAL_USE:", "NOT_WORK_RELATED:", "NON_TECHNICAL:")):
            out.append(entity)
    return out


def found_label(detected: Any) -> str | None:
    """`PII:EMAIL_ADDRESS x1, PII:PHONE_NUMBER x2` -> "an email address and a phone number"."""
    phrases: list[str] = []
    for entity in _entities(detected):
        phrase = FOUND.get(entity, entity.replace("_", " ").lower())
        if phrase not in phrases:
            phrases.append(phrase)
    return _joined(phrases)


# The same kinds in the fewest words, for the short Activity sentence.
SHORT_FOUND: dict[str, str] = {
    "EMAIL_ADDRESS": "email", "PHONE_NUMBER": "phone", "CREDIT_CARD": "card number",
    "CVV": "card security code",
    "IBAN_CODE": "bank account number", "IP_ADDRESS": "IP address", "PERSON": "name",
    "LOCATION": "location", "US_SSN": "social security number",
    "IN_AADHAAR": "Aadhaar number", "IN_PAN": "PAN number", "PASSPORT": "passport number",
    "PASSWORD": "password",
}  # fmt: skip


# Found but only logged: nothing was hidden or stopped for these.
NOTICED = {"prompt_injection", "indirect_prompt_injection"}


def _hidden_and_noticed(detected: Any) -> tuple[list[str], list[str]]:
    """The entities Captain hid, and those it only noticed (a prompt-injection attempt on a
    system that logs it is passed on as it was)."""
    ents = _entities(detected)
    return [e for e in ents if e not in NOTICED], [e for e in ents if e in NOTICED]


def _short_found(detected: Any) -> str | None:
    """`PII:CREDIT_CARD x1, PII:EMAIL_ADDRESS x1` -> "card number and email"."""
    words: list[str] = []
    for entity in _entities(detected):
        w = SHORT_FOUND.get(entity, entity.replace("_", " ").lower())
        if w not in words:
            words.append(w)
    return _joined(words)


def _summary(v: dict[str, Any]) -> str | None:
    """The Activity table's sentence: what happened, without the who (it has its own
    column), the cost (likewise) or, for an ordinary message, the model (shown when the
    row is opened). None means use the full headline."""
    et = str(v.get("event_type") or "")
    d: dict[str, Any] = v.get("details") or {}
    reason = v.get("reason_code")
    tool = v.get("tool")
    # `to` completes "hidden before ...".
    if tool:
        thing, to = f"Use of the tool {tool}", f"it went to the tool {tool}"
    elif v.get("channel") == "BROWSER":
        thing, to = "Message on an AI website", "it went to the AI website"
    else:
        thing, to = "", "sending"
    went = f"{thing} went through" if thing else "Went through"
    stopped = f"{thing} was stopped" if thing else "Stopped"
    if et == EventType.CALL_ALLOWED:
        # Only a skipped POLICY check is worth the reader's attention here: then no rule
        # ran. Other skipped checks are explained when the row is opened.
        if reason == ReasonCode.CONTROL_UNAVAILABLE_FAIL_OPEN:
            return f"{went} without the policy check."
        if d.get("content_inspection") == "skipped":
            return f"{went}. Its content was not checked."
        return f"{went}."
    if et == EventType.CALL_MASKED:
        hidden, noticed = _hidden_and_noticed(d.get("detected"))
        found = _short_found("PII:" + ",PII:".join(hidden)) if hidden else None
        what = found[0].upper() + found[1:] if found else "Personal details"
        extra = " Prompt injection noticed, not stopped." if noticed else ""
        if not hidden and noticed:
            return "Prompt injection noticed, not stopped."
        return f"{what} hidden before {to}.{extra}"
    if et == EventType.CALL_REFUSED:
        if reason == ReasonCode.APPROVAL_REQUIRED:
            return f"{thing} is waiting for approval." if thing else "Waiting for approval."
        if reason == ReasonCode.PERSONAL_USE_DETECTED:
            return f"{stopped}: {_personal_reason(d.get('detected'))}."
        if reason == ReasonCode.NOT_WORK_RELATED_BLOCKED:
            return f"{stopped}: {NOT_WORK_REASON}."
        if reason == ReasonCode.NON_TECHNICAL_BLOCKED:
            return f"{stopped}: {LEGACY_NOT_TECHNICAL_REASON}."
        if short := SHORT_REFUSAL.get(str(reason)):
            return f"{stopped}: {short}."
        found = found_label(d.get("detected"))
        return stopped + (f": it had {found} in it." if found else ".")
    if et == EventType.TOOL_HELD:
        return f"Wants to use the tool {tool}. Waiting for approval."
    if et == EventType.TOOL_EXECUTED:
        ok = str(d.get("outcome") or "ok") == "ok"
        return f"Used the tool {tool}" + ("." if ok else ", but the tool reported a problem.")
    if et == EventType.USAGE_SETTLED:
        return f"Charged for this {'use' if tool else 'message'}."
    if et == EventType.USAGE_RELEASED:
        return "Did not finish, so nothing was charged."
    return None


def _act(v: dict[str, Any]) -> tuple[str, str, str]:
    """What the person did, as (present, past, noun): ("send a message to gpt-4o",
    "sent a message to gpt-4o", "message to gpt-4o")."""
    if v.get("tool"):
        t = f"the tool {v['tool']}"
        return f"use {t}", f"used {t}", f"use of {t}"
    if v.get("channel") == "BROWSER":
        return "send a message on an AI website", "sent a message on an AI website", "message"
    if v.get("model"):
        m = v["model"]
        return f"send a message to {m}", f"sent a message to {m}", f"message to {m}"
    return "use AI", "used AI", "AI use"


def _possessive(who: str) -> str:
    return f"{who}'" if who.endswith("s") else f"{who}'s"


def _result(key: str, headline: str, category: str, who: str, why: str | None) -> dict[str, Any]:
    word, tone = OUTCOMES[key]
    return {
        "headline": _cap(headline),
        "outcome": word,
        "outcome_tone": tone,
        "category": category,
        "who": _cap(who),
        "why": why,
    }


def describe(v: dict[str, Any], names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`v` is an event as the Admin API shows it (event_view): already resolved to people.
    `names` maps a principal id to the name to write for them; without it the id is written,
    which for a person is often their email."""
    shown = (names or {}).get(str(v.get("principal_id") or ""))
    if shown:
        v = {**v, "principal_id": shown}
    out = _describe(v)
    out["who"] = who_column(v.get("principal_id"))
    out["summary"] = _summary(v) or out["headline"]
    return out


def with_answer_flags(item: dict[str, Any], flags: str) -> None:
    """Add 'worth a check' to the row of a request whose answer showed signs of invention."""
    names = [f for f in flags.split(",") if f]
    if not names:
        return
    item["summary"] = f"{str(item.get('summary') or 'Went through.').rstrip('.')}. Worth a check."
    note = "The answer had " + reliability.describe(names) + "."
    item["answer_check"] = note
    item["why"] = item.get("why") or note


def _describe(v: dict[str, Any]) -> dict[str, Any]:
    et = str(v.get("event_type") or "")
    d: dict[str, Any] = v.get("details") or {}
    who = who_label(v.get("principal_id"))
    cat = CATEGORIES.get(et, "Other")
    reason = v.get("reason_code")
    why = REASONS.get(str(reason)) if reason else None
    if reason == ReasonCode.OUTPUT_BLOCKED and d.get("blocked_entity") == "UNSUPPORTED_ANSWER":
        why = "The AI's answer was not supported by the sources it was given, so it was withheld."
    found = found_label(d.get("detected"))
    system = v.get("register_id") or "an AI system"
    do, did, noun = _act(v)

    if et == EventType.CALL_ALLOWED:
        if d.get("fail_open"):
            return _result(
                "allowed",
                f"{who} {did}. It went through, but one safety check could not run.",
                cat, who, REASONS[ReasonCode.CONTROL_UNAVAILABLE_FAIL_OPEN],
            )  # fmt: skip
        if d.get("content_inspection") == "skipped":
            return _result(
                "allowed",
                f"{who} {did}. It went through. Its content was not checked, because this "
                "key is registered for an application or SDK.",
                cat, who, None,
            )  # fmt: skip
        return _result("allowed", f"{who} {did}. It went through.", cat, who, None)
    if et == EventType.CALL_MASKED:
        hidden, noticed = _hidden_and_noticed(d.get("detected"))
        what = found_label("PII:" + ",PII:".join(hidden)) if hidden else None
        extra = (
            " Captain also noticed a prompt-injection attempt; it was logged, not stopped."
            if noticed and what
            else ""
        )
        if what is None and noticed:
            msg = (
                f"{who} {did}. Captain noticed a prompt-injection attempt. "
                "It was logged, not stopped."
            )
        else:
            hid = what or "some personal details"
            msg = f"{who} {did}. Captain hid {hid} before passing it on.{extra}"
        return _result("hidden" if what else "allowed", msg, cat, who, why)
    if et == EventType.CALL_REFUSED:
        extra = f" It had {found} in it." if found else ""
        if reason == ReasonCode.APPROVAL_REQUIRED:
            return _result(
                "waiting",
                f"{who} wants to {do}. It is waiting for someone to approve it.",
                cat, who, why,
            )  # fmt: skip
        if reason == ReasonCode.PERSONAL_USE_DETECTED:
            said = _personal_reason(d.get("detected"))
            extra = f" {said[0].upper()}{said[1:]}."
        if reason in (ReasonCode.NOT_WORK_RELATED_BLOCKED, ReasonCode.NON_TECHNICAL_BLOCKED):
            said = (
                NOT_WORK_REASON
                if reason == ReasonCode.NOT_WORK_RELATED_BLOCKED
                else LEGACY_NOT_TECHNICAL_REASON
            )
            extra = f" {said[0].upper()}{said[1:]}."
        return _result(
            "blocked", f"{who} tried to {do}, but Captain stopped it.{extra}", cat, who, why
        )
    if et == EventType.CALL_OBSERVED:
        return _observed(v, d, who, cat)
    if et == EventType.USAGE_SETTLED:
        cost = money(v.get("cost_micros"))
        basis = v.get("cost_basis")
        est = " (estimated)" if basis not in (None, "CALCULATED") else ""
        return _result("charged", f"{_possessive(who)} {noun} cost {cost}{est}.", cat, who, None)
    if et == EventType.USAGE_RELEASED:
        return _result(
            "returned",
            f"{_possessive(who)} {noun} did not finish, so nothing was charged.",
            cat, who, None,
        )  # fmt: skip
    if et == EventType.TOOL_HELD:
        return _result(
            "waiting",
            f"{who} wants to use the tool {v.get('tool')}. It is waiting for someone to "
            "approve it.",
            cat, who, REASONS[ReasonCode.APPROVAL_REQUIRED],
        )  # fmt: skip
    if et == EventType.TOOL_EXECUTED:
        ok = str(d.get("outcome") or "ok") == "ok"
        return _result(
            "ran" if ok else "failed",
            f"{who} used the tool {v.get('tool')}"
            + ("." if ok else ", but the tool reported a problem."),
            cat, who, None,
        )  # fmt: skip
    if et in (EventType.APPROVAL_DECIDED, EventType.APPROVAL_ESCALATED):
        return _approval(et, d, who, cat)
    if et == EventType.ALERT_RAISED:
        return _result("alert", f"Alert: {d.get('subject') or d.get('kind')}.", cat, who, None)
    if et == EventType.EVALUATION_SCORED:
        low = bool(d.get("low"))
        return _result(
            "low_score" if low else "scored",
            f"An answer from {system} got a quality score of {d.get('overall')} out of 1"
            + (", which is below the alert level." if low else "."),
            cat, who, None,
        )  # fmt: skip
    if et == EventType.ANSWER_FLAGGED:
        flags = [f for f in str(d.get("flags") or "").split(",") if f]
        return _result(
            "flagged",
            f"Worth a check: an answer from {system} may be unreliable.",
            cat, who, "It had " + reliability.describe(flags) + ".",
        )  # fmt: skip
    if et == EventType.EVALUATION_FAILED:
        return _result(
            "failed",
            f"The quality judge could not score an answer from {system}.",
            cat, who, "The judge model was unavailable or answered in the wrong format.",
        )  # fmt: skip
    if et == EventType.IDE_REPORTED:
        return _ide(d, who, cat)
    if et == EventType.SUBJECT_ERASED:
        return _result(
            "erased",
            f"{who} erased a person's identity from the records (data-protection request).",
            cat, who, d.get("reason"),
        )  # fmt: skip
    if et == EventType.INPUT_VIEWED:
        return _result(
            "viewed", f"{who} read what a request had sent.", cat, who, None
        )  # fmt: skip
    return _settings(et, v, d, who, cat)


def _ide(d: dict[str, Any], who: str, cat: str) -> dict[str, Any]:
    editor = EDITOR_NAMES.get(str(d.get("editor") or ""), "editor")
    version = f" {d['editor_version']}" if d.get("editor_version") else ""
    ext = f" {d['extension_version']}" if d.get("extension_version") else ""
    head = f"{_possessive(who)} {editor}{version} has the Captain extension{ext}."
    problems = [p for p in str(d.get("problems") or "").split(",") if p]
    if not problems:
        return _result("connected", f"{head} It is set up correctly.", cat, who, None)
    why = " ".join(IDE_PROBLEMS.get(p, "It reported a setup problem.") for p in problems)
    return _result("attention", head, cat, who, why)


def _observed(v: dict[str, Any], d: dict[str, Any], who: str, cat: str) -> dict[str, Any]:
    vendor = str(d.get("vendor") or "")
    if vendor == "desktop:inventory":
        app = APP_NAMES.get(str(d.get("v_app")), d.get("v_app"))
        state = "running" if d.get("v_running") else "installed"
        return _result("recorded", f"{app} was {state} on a computer used by {who}.", cat, who,
                       REASONS[ReasonCode.OBSERVED_ONLY])  # fmt: skip
    if v.get("coverage") == "BYPASS_DETECTED":
        server = d.get("v_server")
        app = APP_NAMES.get(str(d.get("v_app")), d.get("v_app")) or "An AI app"
        where = d.get("v_remote_host") or "a program on the computer"
        return _result(
            "bypass",
            f"{app} is set up to use the tool server \"{server}\" ({where}) without going "
            "through Captain.",
            cat, who, "Tools used this way are not checked or recorded by Captain.",
        )  # fmt: skip
    source = vendor.replace("_", " ") or "Another tool"
    return _result(
        "recorded",
        f"{source} reported AI use by {who} for {d.get('period') or 'this period'}.",
        cat, who, REASONS[ReasonCode.OBSERVED_ONLY],
    )  # fmt: skip


def _approval(et: str, d: dict[str, Any], who: str, cat: str) -> dict[str, Any]:
    if et == EventType.APPROVAL_ESCALATED:
        return _result(
            "waiting",
            "An approval request was overdue and was sent to backup approvers.",
            cat, who, None,
        )  # fmt: skip
    # The event names the person who DECIDED (approved / rejected, and still on a used
    # approval); for an expired or cancelled request it names the person who asked.
    state = str(d.get("state") or "").upper()
    text = {
        "APPROVED": ("approved", f"{who} approved an action that was waiting for approval."),
        "REJECTED": ("rejected", f"{who} said no to an action that was waiting for approval."),
        "CONSUMED": ("ran", f"An action approved by {who} has now run. Each approval works once."),
        "EXPIRED": ("expired", f"Nobody answered {_possessive(who)} approval request in time."),
        "CANCELLED": (
            "rejected",
            f"{_possessive(who)} approval request was cancelled by an emergency stop.",
        ),
    }.get(state, ("waiting", f"{_possessive(who)} approval request is waiting for a decision."))
    return _result(text[0], text[1], cat, who, d.get("reason"))


def _settings(et: str, v: dict[str, Any], d: dict[str, Any], who: str, cat: str) -> dict[str, Any]:
    reason = d.get("reason")
    if et == EventType.KEY_ISSUED:
        text = f"{who} created a Captain key for {d.get('principal_id')}."
        if d.get("channel"):
            text += (
                f" It is registered for the {d['channel']} and its content is not checked"
                f" (approval: {d.get('approval_ref') or 'none'})."
            )
    elif et == EventType.KEY_REVOKED:
        text = f"{who} revoked the Captain key {d.get('key_id')}."
    elif et == EventType.KEY_ROTATED:
        text = f"{who} replaced the Captain key {d.get('old_key_id')} with {d.get('new_key_id')}."
    elif et == EventType.KILL_SWITCH:
        on = d.get("action") == "activate"
        text = (
            f"{who} switched {'on' if on else 'off'} the emergency stop for "
            f"{_stop_target(d.get('scope'), d.get('target'))}."
            + (" AI use there is stopped until it is switched off." if on else "")
        )
        return _result("alert" if on else "change", text, cat, who, reason)
    elif et == EventType.REGISTER_CHANGED:
        level = TIER_NAMES.get(str(d.get("tier") or ""), "")
        weaker = " Its safety checks were made less strict." if d.get("downgrade") else ""
        retired = (
            " It is now retired, so its keys stop working." if d.get("active") is False else ""
        )
        text = (
            f"{who} changed the AI system {v.get('register_id')}"
            + (f" (risk level: {level})" if level else "")
            + f".{weaker}{retired}"
        )
    elif et == EventType.BUDGET_DEFINED:
        kind = d.get("kind")
        scope = scope_label(d.get("scope"))
        if kind == "rate_limit":
            parts = []
            if d.get("requests_per_minute"):
                parts.append(f"{d['requests_per_minute']} requests a minute")
            if d.get("tokens_per_minute"):
                parts.append(f"{d['tokens_per_minute']:,} tokens a minute")
            text = f"{who} set a limit of {' and '.join(parts)} for {scope}."
        elif kind == "rate_limit_removed":
            text = f"{who} removed the rate limit for {scope}."
        else:
            period = str(d.get("period") or "").lower()
            text = f"{who} set a {period} budget of {money(d.get('limit'))} for {scope}."
    elif et == EventType.BUDGET_OVERRIDE:
        text = (
            f"{who} gave {scope_label(d.get('scope'))} an extra {money(d.get('extra'))} of budget."
        )
    elif et == EventType.POLICY_CHANGED and d.get("document"):  # ADR-017
        text = f"{who} {d.get('action')} the policy document {d['document']}."
    elif et == EventType.POLICY_CHANGED and d.get("action") in ("drafted", "rejected", "withdrawn"):
        what = f": {d['change']}" if d.get("change") else ""
        text = f"{who} {d['action']} a policy change{what}."
    elif et == EventType.POLICY_CHANGED and d.get("rollback_to") is not None:
        text = (f"{who} rolled the policy back to version {d['rollback_to']} "
                f"(now version {d.get('version')}): {d.get('change')}.")  # fmt: skip
    elif et == EventType.POLICY_CHANGED and d.get("change"):
        text = f"{who} changed the policy (version {d.get('version')}): {d['change']}."
    elif et == EventType.POLICY_CHANGED:
        text = f"Policy version {d.get('version')} was put into use."
    elif et == "user.changed":
        user = d.get("user") or d.get("email") or d.get("principal_id") or "a user"
        action = str(d.get("action") or "updated")
        roles = d.get("roles")
        extra = f" Roles: {roles}." if roles and action != "deactivated" else ""
        text = f"{who} {action} the user {user}.{extra}"
    elif et == EventType.COMPANY_CHANGED and d.get("channel"):  # ADR-013
        text = f"{who} set the {d['channel']} release channel to version {d.get('version')}."
    elif et == EventType.COMPANY_CHANGED:
        company = d.get("company") or "a company"
        action = str(d.get("action") or "updated")
        text = f"{who} {action} the client company {company}."
    elif et == EventType.AIKEY_CHANGED:
        provider = d.get("provider_id") or "a provider"
        action = {"added": "added", "replaced": "replaced", "removed": "removed"}.get(
            str(d.get("action")), "changed"
        )
        text = f"{who} {action} the company AI key for {provider}."
    elif et == "org.changed":
        text = f"{who} updated the company settings."
    elif et == "invite.created":
        user = d.get("email") or d.get("user") or d.get("principal_id") or "an administrator"
        text = f"{who} created a sign-in invitation for {user}."
    elif et == "invite.redeemed":
        if d.get("how") == "email link":
            text = f"{who} signed in with an emailed sign-in link."
        else:
            text = f"{who} signed in for the first time with an invitation."
    elif et == EventType.REGISTRY_CHANGED:
        text = f'{who} changed the {d.get("kind")} "{d.get("key")}" in Models & tools.'
    else:
        text = f"{who}: {et.replace('.', ' ')}."
    return _result("change", text, cat, who, reason)


# Alerts: a plain title and what to do, per alert kind.
ALERTS: dict[str, tuple[str, str]] = {
    "budget.threshold": (
        "Budget nearly used up",
        "Check who is spending on Usage by..., then raise the budget on Budgets or ask the "
        "team to slow down. At 100% calls are refused.",
    ),
    "budget.forecast": (
        "Budget on course to run out",
        "At the pace so far this budget will be used up before the period ends. Check who "
        "is spending on Usage by..., and plan a budget change or ask the team to slow down.",
    ),
    "budget.override": (
        "Budget increased by hand",
        "Someone gave extra budget. Check the reason is expected.",
    ),
    "register.downgrade": (
        "Safety controls weakened for an AI system",
        "An AI system was moved to a lower-risk tier or more autonomy. Make sure this was "
        "approved.",
    ),
    "approval.escalated": (
        "Approval request overdue",
        "An action is waiting for approval. Open Approvals and decide it.",
    ),
    "evaluation.low_score": (
        "Low answer quality",
        "The quality judge scored an answer below the alert level. Review the AI system's "
        "recent use on Agents & systems.",
    ),
    "key.new_address": (
        "A key was used from a new network",
        "A Captain key that normally works from one network just appeared on another. Ask the "
        "key's owner if this is expected (working from home, a new office). If not, revoke the "
        "key on Captain keys and issue a new one.",
    ),
    "ledger.lag": (
        "Evidence recording is delayed",
        "The background worker is falling behind. Ask your platform team to check it.",
    ),
    "key.inspection_exempt": (
        "Key issued without content checks",
        "A key was registered for an application or SDK, so its prompts and replies are not "
        "checked. Confirm the approval reference and that the key is only used by that "
        "application.",
    ),
    "import.failed": (
        "Usage import failed",
        "Usage reported by another tool (such as Copilot) could not be imported. Check its "
        "settings and access.",
    ),
}


def describe_alert(kind: str) -> dict[str, str]:
    title, todo = ALERTS.get(kind, (kind.replace(".", " ").replace("_", " ").capitalize(), ""))
    return {"title": title, "what_to_do": todo}
