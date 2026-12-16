"""Build the production Captain Core from environment settings.

Secrets (pepper, SMTP password, database password) are injected as environment
variables by the client's secret store; they are never in code or config files.

| Variable                          | Required | Meaning                                         |
|-----------------------------------|----------|-------------------------------------------------|
| CAPTAIN_DATABASE_URL              | yes      | postgresql+psycopg://user:pw@host:5432/db       |
| CAPTAIN_KEY_PEPPER                | yes      | ≥ 32 bytes as hex; HMAC pepper for virtual keys |
| CAPTAIN_OPA_URL                   |          | default http://127.0.0.1:8181                   |
| CAPTAIN_LEDGER_KEY                | yes      | pem:<path> (dev), azurekv:<Key Vault key URL> or |
|                                   |          | awskms:<KMS key ARN> (ECC_NIST_P256, sign)       |
| CAPTAIN_LEDGER_KEY_ID             |          | default "ledger-1"                              |
| CAPTAIN_LEDGER_PUBLIC_KEYS_DIR    |          | <key_id>.pem files of retired keys (rotation)   |
| CAPTAIN_WORM                      | yes      | dir:<path> (dev) · s3:<bucket>[/<prefix>] ·     |
|                                   |          | azure:<account_url>|<container> (production)    |
| CAPTAIN_REQUIRE_BUDGET            |          | default 1: refuse calls no hard budget covers   |
| CAPTAIN_WORM_RETENTION_DAYS       |          | anchor retention, default 400 (min 183)         |
| CAPTAIN_GUARD_URLS                |          | comma list of guard endpoints (≥2 for HA)       |
| CAPTAIN_GUARD_FALLBACK            |          | approved hosted fallback guard endpoint         |
| CAPTAIN_GUARD_TIMEOUT_MS          |          | wait per guard call, default 300                |
| CAPTAIN_PRESIDIO                  |          | "1" to add Presidio NER (needs the extra)       |
| CAPTAIN_APPROVERS                 |          | JSON {"<register_id>": ["approver", …], "*": […]}|
| CAPTAIN_ESCALATION_APPROVERS      |          | comma list of backup approvers                  |
| CAPTAIN_OIDC_ISSUERS              |          | JSON [{"issuer","audience","jwks_uri"}]         |
| CAPTAIN_SMTP_HOST / _PORT / _FROM |          | alert e-mail; _USER / _PASSWORD optional        |
| CAPTAIN_ALERT_RECIPIENTS          |          | comma list for alerts without own recipients    |
| CAPTAIN_SERVICENOW_URL/_USER/_PASSWORD |     | open ServiceNow incidents for alerts            |
| CAPTAIN_TEAMS_WEBHOOK_URL / _MIN_SEVERITY |  | alerts to a Teams channel (WARNING and up)      |
| CAPTAIN_SLACK_WEBHOOK_URL / _MIN_SEVERITY |  | alerts to a Slack channel (WARNING and up)      |
| CAPTAIN_SIEM_URL / _TOKEN / _FORMAT |  | every alert to a SIEM (json or splunk)          |
| CAPTAIN_METRICS_TOKEN           |          | serves /metrics (Prometheus) to this bearer     |
| CAPTAIN_OTLP_URL                |          | OpenTelemetry collector for request spans       |
| CAPTAIN_SERVICENOW_MIN_SEVERITY / _GROUP |   | INFO|WARNING|CRITICAL (default) / assignment group|
| CAPTAIN_JUDGE_URL                 |          | in-perimeter OpenAI-compatible judge; unset = no |
|                                   |          | live evaluation (ADR-005). Never a hosted model  |
| CAPTAIN_JUDGE_MODEL / _KEY        |          | judge model name (required with the URL) / key  |
| CAPTAIN_CLASSIFIER_URL            |          | in-perimeter OpenAI-compatible model for a       |
|                                   |          | second personal-use check (ADR-009); unset =     |
|                                   |          | keywords only. Never a hosted model              |
| CAPTAIN_CLASSIFIER_MODEL / _KEY   |          | its model name (required with the URL) / key     |
| CAPTAIN_CLASSIFIER_TIMEOUT_S      |          | seconds to wait for it, default 3                |
| CAPTAIN_WORK_TERMS                |          | comma list of the company's own words (products, |
|                                   |          | projects, clients): count as work (ADR-009)      |
| CAPTAIN_ANSWER_CHECK              |          | on (default) / off / block: log answers that may |
|                                   |          | be made up ("Worth a check"). block also holds   |
|                                   |          | back answers the judge (CAPTAIN_JUDGE_URL) finds |
|                                   |          | unsupported, Tier 1-2, non-streamed only         |
| CAPTAIN_EVAL_RUBRIC               |          | rubric file (policies/evaluation/rubric.json)    |
| CAPTAIN_EVAL_SAMPLE_RATE          |          | one rate for every judged tier (overrides 10/5) |
| CAPTAIN_EVAL_TIER_RATES           |          | JSON {"TIER_1": 0.10, "TIER_2": 0.05} (default)  |
| CAPTAIN_SECRETS_KEY               |          | AI keys entered on screen: hex:<64 hex> (dev) or |
|                                   |          | azurekv:<Key Vault RSA key URL> or awskms:<KMS   |
|                                   |          | symmetric key ARN>; unset = off                  |
| CAPTAIN_EVAL_RATES                |          | JSON {"<register_id>": rate} per-entry overrides|
| CAPTAIN_ALLOW_INSPECTION_EXEMPT_KEYS |       | "1" lets API/SDK-bound keys skip content        |
|                                   |          | inspection. Default off; needs owner approval.  |
|                                   |          | Read at process start: restart to change it     |
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from sqlalchemy import create_engine

from captain.core.alerts import EmailNotifier, LogNotifier, Notifier, Severity
from captain.core.evaluation.judge import HttpJudgeClient, Rubric
from captain.core.evaluation.service import DEFAULT_SAMPLE_RATE, DEFAULT_TIER_RATES
from captain.core.factory import BuiltCore, CoreInfra, build_core
from captain.core.guardrails.detectors import Detector, RegexPiiDetector
from captain.core.guardrails.guard import HttpGuardClient
from captain.core.guardrails.personal_use_model import HttpPersonalUseModel
from captain.core.identity.oidc import HttpJwks, IssuerConfig, WorkloadAuthenticator
from captain.core.ledger.chain import KeyRingVerifier, PublicKey, Signer, load_public_key_pem
from captain.core.ledger.service import DirectoryWormStore, WormStore
from captain.core.ledger.signers import (
    AwsKmsSigner,
    AzureKeyVaultSigner,
    PemFileSigner,
    parse_key_url,
    parse_kms_key_arn,
)
from captain.core.ledger.worm_cloud import AzureImmutableBlobWormStore, S3ObjectLockWormStore
from captain.core.models import ApprovalTicket, GovernanceRequest
from captain.core.policy.opa import OpaPolicyEngine
from captain.core.purpose.base import PurposeClassifier
from captain.core.purpose.rules import RulesPurposeClassifier
from captain.core.registry.service import RegistryService
from captain.core.secrets_store import KeyWrapper, SecretsService, build_wrapper
from captain.core.servicenow import ServiceNowNotifier
from captain.core.siem import SiemNotifier
from captain.core.slack import SlackNotifier
from captain.core.teams import TeamsNotifier
from captain.db.bus import PostgresBus
from captain.db.policy_store import PgPolicyDocuments, PgPolicyProposals, PgPolicySettings
from captain.db.registry_store import PgRegistryStore
from captain.db.rejected_store import PgRejectedStore
from captain.db.scrub import PgScrubber
from captain.db.stores import (
    PgAddressStore,
    PgAlertStore,
    PgApprovalStore,
    PgBudgetCatalog,
    PgBudgetStore,
    PgContextStore,
    PgIdentityStore,
    PgKillSwitchStore,
    PgLedgerStore,
    PgRegisterStore,
    PgSecretStore,
    PgSubjectStore,
    PgWorkloadBindings,
    load_price_catalog,
)
from captain.envfile import current_env


class ConfigError(ValueError):
    pass


# The reviewed rubric in this repository; containers set CAPTAIN_EVAL_RUBRIC.
DEFAULT_RUBRIC = Path(__file__).resolve().parents[2] / "policies" / "evaluation" / "rubric.json"


@dataclass(frozen=True)
class Settings:
    database_url: str
    pepper: bytes
    opa_url: str
    ledger_key_path: Path
    ledger_key_spec: str  # pem:<path> | azurekv:<key URL> | awskms:<key ARN>
    ledger_key_id: str
    public_keys_dir: Path | None
    worm: str  # dir:<path> | s3:<bucket>[/<prefix>] | azure:<account_url>|<container>
    worm_retention_days: int
    require_budget: bool
    inspection_exempt_keys: bool
    guard_urls: tuple[str, ...]
    guard_fallback: str | None
    presidio: bool
    purpose_classifier: str  # off | rules
    approvers: dict[str, tuple[str, ...]]
    escalation: tuple[str, ...]
    oidc_issuers: tuple[IssuerConfig, ...]
    smtp: dict[str, str]
    alert_recipients: tuple[str, ...]
    servicenow: dict[str, str]
    teams: dict[str, str]
    slack: dict[str, str]
    siem: dict[str, str]
    judge_url: str | None = None
    judge_model: str | None = None
    judge_key: str | None = None
    eval_rubric: Path = DEFAULT_RUBRIC
    eval_sample_rate: float = DEFAULT_SAMPLE_RATE
    eval_rates: dict[str, float] = field(default_factory=dict)
    eval_tier_rates: dict[str, float] = field(default_factory=dict)
    secrets_key: str | None = None  # CAPTAIN_SECRETS_KEY
    classifier_url: str | None = None  # CAPTAIN_CLASSIFIER_URL: personal-use model
    classifier_model: str | None = None
    classifier_key: str | None = None
    classifier_timeout_s: float = 3.0
    guard_timeout_ms: int = 300
    work_terms: tuple[str, ...] = ()  # CAPTAIN_WORK_TERMS: company product/project names
    answer_check: bool = True  # CAPTAIN_ANSWER_CHECK: off/false/0/no turns the answer check off
    answer_block: bool = False  # CAPTAIN_ANSWER_CHECK=block: also withhold unsupported answers


def _csv(v: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in (v or "").split(",") if x.strip())


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    if env is None:
        env = current_env()  # real env wins over .env

    def need(k: str) -> str:
        v = env.get(k)
        if not v:
            raise ConfigError(
                f"{k} is required (set it in the environment or in backend/.env; "
                "for local development run: python -m captain.devsetup)"
            )
        return v

    raw_pepper = need("CAPTAIN_KEY_PEPPER")  # outside the try: a missing value is not "bad hex"
    try:
        pepper = bytes.fromhex(raw_pepper)
    except ValueError as e:
        raise ConfigError("CAPTAIN_KEY_PEPPER must be hex") from e
    if len(pepper) < 32:
        raise ConfigError("CAPTAIN_KEY_PEPPER must be at least 32 bytes")
    signer = need("CAPTAIN_LEDGER_KEY")
    if not signer.startswith(("pem:", "azurekv:", "awskms:")):
        raise ConfigError(
            "CAPTAIN_LEDGER_KEY must be pem:<path> (development), azurekv:<Key Vault key URL> "
            "or awskms:<KMS key ARN>"
        )
    try:
        if signer.startswith("azurekv:"):
            parse_key_url(signer[len("azurekv:") :])
        if signer.startswith("awskms:"):
            parse_kms_key_arn(signer[len("awskms:") :])
    except ValueError as e:
        raise ConfigError(f"CAPTAIN_LEDGER_KEY: {e}") from e
    approvers_raw = json.loads(env.get("CAPTAIN_APPROVERS", "{}"))
    issuers = json.loads(env.get("CAPTAIN_OIDC_ISSUERS", "[]"))
    pk_dir = env.get("CAPTAIN_LEDGER_PUBLIC_KEYS_DIR")
    return Settings(
        database_url=need("CAPTAIN_DATABASE_URL"),
        pepper=pepper,
        opa_url=env.get("CAPTAIN_OPA_URL", "http://127.0.0.1:8181"),
        ledger_key_path=Path(signer[4:]) if signer.startswith("pem:") else Path(),
        ledger_key_spec=signer,
        ledger_key_id=env.get("CAPTAIN_LEDGER_KEY_ID", "ledger-1"),
        public_keys_dir=Path(pk_dir) if pk_dir else None,
        worm=env.get("CAPTAIN_WORM")
        or (
            f"dir:{env['CAPTAIN_WORM_DIR']}"
            if env.get("CAPTAIN_WORM_DIR")
            else need("CAPTAIN_WORM")
        ),
        worm_retention_days=int(env.get("CAPTAIN_WORM_RETENTION_DAYS", "400")),
        require_budget=env.get("CAPTAIN_REQUIRE_BUDGET", "1") != "0",
        inspection_exempt_keys=env.get("CAPTAIN_ALLOW_INSPECTION_EXEMPT_KEYS") == "1",
        guard_urls=_csv(env.get("CAPTAIN_GUARD_URLS")),
        guard_fallback=env.get("CAPTAIN_GUARD_FALLBACK") or None,
        guard_timeout_ms=int(env.get("CAPTAIN_GUARD_TIMEOUT_MS", "300")),
        presidio=env.get("CAPTAIN_PRESIDIO") == "1",
        purpose_classifier=env.get("CAPTAIN_PURPOSE_CLASSIFIER", "off").strip().lower(),
        approvers={k: tuple(v) for k, v in approvers_raw.items()},
        escalation=_csv(env.get("CAPTAIN_ESCALATION_APPROVERS")),
        oidc_issuers=tuple(
            IssuerConfig(i["issuer"], i["audience"], i["jwks_uri"]) for i in issuers
        ),
        smtp={
            k: env[f"CAPTAIN_SMTP_{k}"]
            for k in ("HOST", "PORT", "FROM", "USER", "PASSWORD")
            if env.get(f"CAPTAIN_SMTP_{k}")
        },  # fmt: skip
        alert_recipients=_csv(env.get("CAPTAIN_ALERT_RECIPIENTS")),
        teams={
            k: env[f"CAPTAIN_TEAMS_{k}"]
            for k in ("WEBHOOK_URL", "MIN_SEVERITY")
            if env.get(f"CAPTAIN_TEAMS_{k}")
        },
        slack={
            k: env[f"CAPTAIN_SLACK_{k}"]
            for k in ("WEBHOOK_URL", "MIN_SEVERITY")
            if env.get(f"CAPTAIN_SLACK_{k}")
        },
        siem={
            k: env[f"CAPTAIN_SIEM_{k}"]
            for k in ("URL", "TOKEN", "FORMAT", "MIN_SEVERITY")
            if env.get(f"CAPTAIN_SIEM_{k}")
        },
        servicenow={
            k: env[f"CAPTAIN_SERVICENOW_{k}"]
            for k in ("URL", "USER", "PASSWORD", "MIN_SEVERITY", "GROUP")
            if env.get(f"CAPTAIN_SERVICENOW_{k}")
        },
        **_eval_settings(env),
        secrets_key=env.get("CAPTAIN_SECRETS_KEY") or None,
        **_classifier_settings(env),
        work_terms=_csv(env.get("CAPTAIN_WORK_TERMS")),
        answer_check=(env.get("CAPTAIN_ANSWER_CHECK") or "on").strip().lower()
        not in ("off", "false", "0", "no"),
        answer_block=(env.get("CAPTAIN_ANSWER_CHECK") or "").strip().lower() == "block",
    )


def _timeout(value: str | None) -> float:
    seconds = float(value or 3)
    if not 0 < seconds <= 60:
        raise ConfigError("CAPTAIN_CLASSIFIER_TIMEOUT_S must be between 0 and 60 seconds")
    return seconds


class _ClassifierSettings(TypedDict):
    classifier_url: str | None
    classifier_model: str | None
    classifier_key: str | None
    classifier_timeout_s: float


def _classifier_settings(env: Mapping[str, str]) -> _ClassifierSettings:
    url = env.get("CAPTAIN_CLASSIFIER_URL") or None
    model = env.get("CAPTAIN_CLASSIFIER_MODEL") or None
    if url and not model:
        raise ConfigError("CAPTAIN_CLASSIFIER_MODEL is required when CAPTAIN_CLASSIFIER_URL is set")
    return {
        "classifier_url": url,
        "classifier_model": model,
        "classifier_key": env.get("CAPTAIN_CLASSIFIER_KEY") or None,
        "classifier_timeout_s": _timeout(env.get("CAPTAIN_CLASSIFIER_TIMEOUT_S")),
    }


class _EvalSettings(TypedDict):
    judge_url: str | None
    judge_model: str | None
    judge_key: str | None
    eval_rubric: Path
    eval_sample_rate: float
    eval_rates: dict[str, float]
    eval_tier_rates: dict[str, float]


def _eval_settings(env: Mapping[str, str]) -> _EvalSettings:
    url = env.get("CAPTAIN_JUDGE_URL") or None
    model = env.get("CAPTAIN_JUDGE_MODEL") or None
    if url and not model:
        raise ConfigError("CAPTAIN_JUDGE_MODEL is required when CAPTAIN_JUDGE_URL is set")
    rate = float(env.get("CAPTAIN_EVAL_SAMPLE_RATE", str(DEFAULT_SAMPLE_RATE)))
    rates = {str(k): float(v) for k, v in json.loads(env.get("CAPTAIN_EVAL_RATES", "{}")).items()}
    # A single CAPTAIN_EVAL_SAMPLE_RATE keeps its old meaning (every judged tier); without it
    # Tier 1 is judged at 10% and Tier 2 at 5%. CAPTAIN_EVAL_TIER_RATES overrides either.
    tier_rates = {} if "CAPTAIN_EVAL_SAMPLE_RATE" in env else dict(DEFAULT_TIER_RATES)
    tier_rates.update(
        {str(k): float(v) for k, v in json.loads(env.get("CAPTAIN_EVAL_TIER_RATES", "{}")).items()}
    )
    if set(tier_rates) - {"TIER_1", "TIER_2"}:
        raise ConfigError("CAPTAIN_EVAL_TIER_RATES may only name TIER_1 and TIER_2")
    if not all(0 <= r <= 1 for r in (rate, *rates.values(), *tier_rates.values())):
        raise ConfigError("evaluation sample rates must be between 0 and 1")
    rubric = env.get("CAPTAIN_EVAL_RUBRIC")
    return {
        "judge_url": url,
        "judge_model": model,
        "judge_key": env.get("CAPTAIN_JUDGE_KEY") or None,
        "eval_rubric": Path(rubric) if rubric else DEFAULT_RUBRIC,
        "eval_sample_rate": rate,
        "eval_rates": rates,
        "eval_tier_rates": tier_rates,
    }


def _pii(presidio: bool) -> Detector | None:
    if not presidio:
        return None
    from presidio_analyzer import AnalyzerEngine  # optional extra

    from captain.core.guardrails.presidio import CombinedDetector, PresidioDetector

    return CombinedDetector(RegexPiiDetector(), PresidioDetector(AnalyzerEngine()))


def _purpose(s: Settings) -> PurposeClassifier | None:
    """Which purpose classifier judges prompts: off, or the word-list rules. The one place
    a classifier is chosen; the policy, the gateway and the browser extension only see its
    report."""
    name = s.purpose_classifier
    if name == "off":
        return None
    if name == "rules":
        return RulesPurposeClassifier()
    raise ConfigError(f"CAPTAIN_PURPOSE_CLASSIFIER: unknown classifier '{name}' (use off or rules)")


def build_worm(spec: str, retention_days: int) -> WormStore:
    """Write-once anchor storage. Cloud stores are checked at startup: Captain refuses
    to run if the bucket/container is not set up for write-once."""
    kind, _, rest = spec.partition(":")
    if kind == "dir":
        return DirectoryWormStore(Path(rest))
    if kind == "s3":
        import boto3  # optional extra: pip install -e ".[aws]"

        bucket, _, prefix = rest.partition("/")
        s3 = S3ObjectLockWormStore(
            boto3.client("s3"),
            bucket,
            (prefix.rstrip("/") + "/") if prefix else "captain/anchors/",
            retention_days,
        )
        s3.verify_configuration()
        return s3
    if kind == "azure":
        from azure.identity import DefaultAzureCredential  # optional extra: ".[azure]"
        from azure.storage.blob import ContainerClient

        account_url, _, container = rest.partition("|")
        az = AzureImmutableBlobWormStore(
            ContainerClient(account_url, container, credential=DefaultAzureCredential())
        )
        az.verify_configuration()
        return az
    raise ConfigError(f"CAPTAIN_WORM must start with dir:, s3: or azure: (got {kind!r})")


def build_from_settings(s: Settings) -> BuiltCore:
    pool = int(current_env().get("CAPTAIN_DB_POOL_SIZE", "20"))
    engine = create_engine(s.database_url, pool_size=pool, max_overflow=pool, pool_pre_ping=True)
    signer: Signer
    if s.ledger_key_spec.startswith("azurekv:"):
        signer, public = AzureKeyVaultSigner.from_key_url(s.ledger_key_spec[len("azurekv:") :])
    elif s.ledger_key_spec.startswith("awskms:"):
        signer, public = AwsKmsSigner.from_key_arn(s.ledger_key_spec[len("awskms:") :])
    else:
        pem = PemFileSigner(s.ledger_key_id, s.ledger_key_path)
        signer, public = pem, pem.public_key()
    keys: dict[str, PublicKey] = {signer.key_id: public}
    if s.public_keys_dir:
        for p in s.public_keys_dir.glob("*.pem"):
            keys.setdefault(p.stem, load_public_key_pem(p.read_bytes()))
    notifiers: list[Notifier] = [LogNotifier()]
    if "HOST" in s.smtp:
        notifiers.append(EmailNotifier(
            s.smtp["HOST"], int(s.smtp.get("PORT", "587")), s.smtp.get("FROM", "captain@localhost"),
            s.smtp.get("USER"), s.smtp.get("PASSWORD"),
        ))  # fmt: skip
    if "URL" in s.servicenow:
        notifiers.append(
            ServiceNowNotifier(
                s.servicenow["URL"],
                s.servicenow.get("USER", ""),
                s.servicenow.get("PASSWORD", ""),
                Severity(s.servicenow.get("MIN_SEVERITY", "CRITICAL")),
                s.servicenow.get("GROUP"),
            )
        )
    if "WEBHOOK_URL" in s.teams:
        notifiers.append(
            TeamsNotifier(s.teams["WEBHOOK_URL"], Severity(s.teams.get("MIN_SEVERITY", "WARNING")))
        )
    if "WEBHOOK_URL" in s.slack:
        notifiers.append(
            SlackNotifier(s.slack["WEBHOOK_URL"], Severity(s.slack.get("MIN_SEVERITY", "WARNING")))
        )
    if "URL" in s.siem:
        notifiers.append(
            SiemNotifier(
                s.siem["URL"],
                s.siem.get("TOKEN"),
                s.siem.get("FORMAT", "json"),
                Severity(s.siem.get("MIN_SEVERITY", "INFO")),
            )
        )
    issuers = {i.issuer: i for i in s.oidc_issuers}

    def approvers(req: GovernanceRequest) -> tuple[str, ...]:
        return s.approvers.get(req.context.register_entry.id) or s.approvers.get("*", ())

    return build_core(
        CoreInfra(
            pepper=s.pepper,
            policy=OpaPolicyEngine(s.opa_url),
            guard=(
                HttpGuardClient(
                    list(s.guard_urls), s.guard_fallback, timeout_s=s.guard_timeout_ms / 1000
                )
                if s.guard_urls
                else None
            ),
            signer=signer,
            verifier=KeyRingVerifier(keys),
            approvers=approvers,
            bus=PostgresBus(s.database_url),
            identity_store=PgIdentityStore(engine),
            context_store=PgContextStore(engine),
            register_store=PgRegisterStore(engine),
            killswitch_store=PgKillSwitchStore(engine),
            budget_catalog=PgBudgetCatalog(engine),
            budget_store=PgBudgetStore(engine),
            approval_store=PgApprovalStore(engine),
            ledger_store=PgLedgerStore(engine),
            worm=build_worm(s.worm, s.worm_retention_days),
            workload=WorkloadAuthenticator(issuers, HttpJwks(issuers), PgWorkloadBindings(engine))
            if issuers
            else None,
            pii=_pii(s.presidio),
            personal_model=HttpPersonalUseModel(
                s.classifier_url,
                s.classifier_model,
                s.classifier_key,
                timeout_s=s.classifier_timeout_s,
            )
            if s.classifier_url and s.classifier_model
            else None,
            purpose=_purpose(s),
            work_terms=s.work_terms,
            answer_check=s.answer_check,
            answer_block=s.answer_block,
            notifiers=tuple(notifiers),
            alert_store=PgAlertStore(engine),
            address_store=PgAddressStore(engine),
            registry=RegistryService(PgRegistryStore(engine)),
            require_budget=s.require_budget,
            inspection_exempt_keys=s.inspection_exempt_keys,
            prices=load_price_catalog(engine),
            alert_recipients=lambda a: s.alert_recipients,
            judge=HttpJudgeClient(s.judge_url, s.judge_model or "", s.judge_key)
            if s.judge_url
            else None,
            rubric=Rubric.load(s.eval_rubric) if s.judge_url else None,
            eval_default_rate=s.eval_sample_rate,
            eval_rates=s.eval_rates,
            eval_tier_rates=s.eval_tier_rates,
            subject_store=PgSubjectStore(engine),
            scrubber=PgScrubber(engine),
            # ADR-016: requests' text, only with a key to encrypt it.
            policy_settings=PgPolicySettings(engine),
            policy_documents=PgPolicyDocuments(engine),
            policy_proposals=PgPolicyProposals(engine),
            rejected_store=PgRejectedStore(engine),
            rejected_wrapper=_wrapper(s),
            rejected_background=True,
            rejected_days=int(current_env().get("CAPTAIN_REJECTED_INPUT_DAYS", "30")),
            rejected_tier_days=parse_tier_days(current_env().get("CAPTAIN_INPUT_LOG_DAYS_BY_TIER")),
        )
    )


def build_from_env() -> tuple[BuiltCore, Settings]:
    s = load_settings()
    return build_from_settings(s), s


def escalation_approvers_from_env() -> Callable[[ApprovalTicket], tuple[str, ...]]:
    env = current_env()
    backup = _csv(env.get("CAPTAIN_ESCALATION_APPROVERS"))

    def resolve(_: ApprovalTicket) -> tuple[str, ...]:
        return backup

    return resolve


def parse_tier_days(raw: str | None) -> dict[str, int]:
    """CAPTAIN_INPUT_LOG_DAYS_BY_TIER, for example {"TIER_1": 90, "TIER_4": 0}: days to keep
    the (masked) text of requests, per risk level; 0 keeps none (metadata only). A level that
    is not listed uses CAPTAIN_REJECTED_INPUT_DAYS. Anything else is refused at start-up."""
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ValueError("CAPTAIN_INPUT_LOG_DAYS_BY_TIER must be JSON") from e
    ok = isinstance(data, dict) and all(
        k in ("TIER_1", "TIER_2", "TIER_3", "TIER_4") and type(v) is int and 0 <= v <= 365
        for k, v in data.items()
    )
    if not ok:
        raise ValueError(
            "CAPTAIN_INPUT_LOG_DAYS_BY_TIER: use levels TIER_1 to TIER_4 and whole days 0 to 365"
        )
    return dict(data)


def _wrapper(s: Settings) -> KeyWrapper | None:
    """The master key that wraps what Captain stores encrypted; None when not configured."""
    if not s.secrets_key:
        return None
    try:
        return build_wrapper(s.secrets_key)
    except ValueError as e:
        raise ConfigError(f"CAPTAIN_SECRETS_KEY: {e}") from e


def build_secrets(s: Settings, engine: Any) -> SecretsService | None:
    """Company AI keys stored encrypted in Captain (plan step 3); None when not configured."""
    wrapper = _wrapper(s)
    return SecretsService(PgSecretStore(engine), wrapper) if wrapper else None
