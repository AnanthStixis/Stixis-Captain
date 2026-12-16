from __future__ import annotations

import httpx
import pytest

from captain.core.guardrails.detectors import (
    RegexPiiDetector,
    SecretDetector,
    luhn_ok,
    verhoeff_ok,
)
from captain.core.guardrails.guard import GuardScore, GuardUnavailableError, HttpGuardClient
from captain.core.guardrails.masking import MaskMap, mask
from captain.core.guardrails.service import GuardrailService, apply_redaction
from captain.core.guardrails.streaming import OutputBlockedError, StreamGuard
from captain.core.models import ContentRef, FindingType, RiskTier

# Test fixtures only: well-known checksum-valid test numbers, not real identifiers.
VISA_TEST = "4111 1111 1111 1111"
AADHAAR_TEST = "2341 2341 2346"  # Verhoeff-valid synthetic value


class FixedGuard:
    def __init__(self, injection: float = 0.0, fail: bool = False) -> None:
        self.injection, self.fail, self.calls = injection, fail, 0

    def classify(self, text: str) -> GuardScore:
        self.calls += 1
        if self.fail:
            raise GuardUnavailableError("down")
        return GuardScore(self.injection, 0.0, "fixed")


def entities(text: str) -> set[str]:
    return {s.entity for s in RegexPiiDetector().detect(text)}


def test_checksums() -> None:
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert verhoeff_ok(AADHAAR_TEST.replace(" ", ""))
    assert not verhoeff_ok("234123412347")


def test_pii_detection() -> None:
    assert entities("mail a.b@example.com now") == {"EMAIL_ADDRESS"}
    assert entities(f"card {VISA_TEST}") == {"CREDIT_CARD"}
    assert entities("card 4111 1111 1111 1112") == set()  # fails Luhn
    assert entities(f"aadhaar {AADHAAR_TEST}") == {"IN_AADHAAR"}
    assert entities("pan ABCPE1234F") == {"IN_PAN"}
    assert entities("call +91 98765 43210") == {"PHONE_NUMBER"}
    assert entities("nothing to see") == set()


def test_card_security_code_is_found_by_its_name_only() -> None:
    for text in (
        "test card 5555 5555 5555 4444, expiry 12/28, CVV 123",
        "cvc: 4567",
        "CVV2 = 987",
        "the security code is 321",
        "card verification value 456",
    ):
        assert "CVV" in entities(text), text
    spans = RegexPiiDetector().detect("expiry 12/28, CVV 123")
    assert [("expiry 12/28, CVV 123")[s.start : s.end] for s in spans] == ["123"]
    # Numbers with no security-code name before them, and longer numbers, are left alone.
    for text in ("expiry 12/28 and order 123", "cvv", "CVV 12345", "security code review 2024"):
        assert "CVV" not in entities(text), text


def test_iban_is_found_by_shape_and_check_digits() -> None:
    for text in (
        "check this IBAN GB82 WEST 1234 5698 7654 32 is valid",
        "account GB82WEST12345698765432",
        "DE89 3704 0044 0532 0130 00",
    ):
        assert entities(text) == {"IBAN_CODE"}, text
    # Wrong check digits, lower case and ordinary codes are left alone.
    for text in (
        "GB83 WEST 1234 5698 7654 32",
        "gb82 west 1234 5698 7654 32",
        "ticket AB12 CD34 EF56",
    ):
        assert "IBAN_CODE" not in entities(text), text


def test_indian_pan_and_mobile_numbers_are_found_by_shape() -> None:
    # A PAN is matched by its shape, so a mistyped or test PAN is still masked.
    assert entities("Customer PAN is ABCDE1234F") == {"IN_PAN"}
    # A mobile number needs no +91 when it is written as 5+5 or has a phone word before it.
    assert entities("phone 98765 43210") == {"PHONE_NUMBER"}
    assert entities("mobile no: 9876543210") == {"PHONE_NUMBER"}
    # Ordinary numbers and codes are left alone.
    assert entities("order number 9876543210 shipped") == set()
    assert entities("ticket ABCDE12345 opened") == set()
    assert entities("version 1234 5678 released") == set()


def test_secret_detection() -> None:
    hits = {
        s.entity for s in SecretDetector().detect("key AKIAABCDEFGHIJKLMNOP and ghp_" + "a" * 36)
    }
    assert hits == {"AWS_ACCESS_KEY", "GITHUB_TOKEN"}


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("password=sumo@1234", "sumo@1234"),
        ('password is "sumo@1234"', "sumo@1234"),
        ("my password is hunter2, keep it safe", "hunter2"),
        ("DB_PASSWORD: S3cret!", "S3cret!"),
        ('{"password": "Abcd"}', "Abcd"),
        ("pwd = x9!kq", "x9!kq"),
        ("Passphrase was correct-horse-battery", "correct-horse-battery"),
    ],
)
def test_password_value_is_found(text: str, value: str) -> None:
    spans = [s for s in SecretDetector().detect(text) if s.entity == "PASSWORD"]
    assert [text[s.start : s.end] for s in spans] == [value]
    assert all(s.type is FindingType.SECRET for s in spans)


@pytest.mark.parametrize(
    "text",
    [
        "Please reset your password.",
        "The password is required.",
        "password is incorrect",
        "passwords are hashed with bcrypt",
        "password: ********",
        "password=${DB_PASS}",
        "password = os.environ['DB_PASSWORD']",
        "password=<your password>",
        "password = get_password()",
        "bypass: 1234",
    ],
)
def test_password_words_without_a_value_are_ignored(text: str) -> None:
    assert [s for s in SecretDetector().detect(text) if s.entity == "PASSWORD"] == []


def test_mask_consistent_and_restorable() -> None:
    text = "a@x.com wrote to b@y.org and a@x.com"
    m = MaskMap()
    masked = mask(text, RegexPiiDetector().detect(text), m)
    assert masked == "<EMAIL_ADDRESS_1> wrote to <EMAIL_ADDRESS_2> and <EMAIL_ADDRESS_1>"
    assert m.restore(masked) == text
    assert "a@x.com" not in repr(m)


def test_pipeline_tiers_and_guard_skipped_for_tier4() -> None:
    g = FixedGuard(injection=0.9)
    svc = GuardrailService(g)
    rep = svc.inspect([ContentRef(text="hi a@x.com")], RiskTier.TIER_2)
    types = {f.type for f in rep.findings}
    assert types == {FindingType.PII, FindingType.INJECTION} and g.calls == 1
    svc.inspect([ContentRef(text="hi")], RiskTier.TIER_4)
    assert g.calls == 1


def test_guard_down_is_reported_not_hidden() -> None:
    rep = GuardrailService(FixedGuard(fail=True)).inspect([ContentRef(text="x")], RiskTier.TIER_1)
    assert rep.guard_unavailable


def test_findings_never_contain_text() -> None:
    rep = GuardrailService(FixedGuard()).inspect([ContentRef(text="me@x.com")], RiskTier.TIER_3)
    assert "me@x.com" not in repr(rep.findings)


def test_hash_only_content_is_skipped() -> None:
    rep = GuardrailService(FixedGuard()).inspect([ContentRef(content_hmac="h")], RiskTier.TIER_1)
    assert rep.findings == []


def test_oversize() -> None:
    rep = GuardrailService(None, max_content_chars=5).inspect(
        [ContentRef(text="123456")], RiskTier.TIER_4
    )
    assert rep.oversize


def test_apply_redaction() -> None:
    c = [ContentRef(text="mail me@x.com")]
    rep = GuardrailService(None).inspect(c, RiskTier.TIER_4)
    red = apply_redaction(c, rep.findings, MaskMap())
    assert red[0].text == "mail <EMAIL_ADDRESS_1>"


def test_http_guard_failover_and_cache() -> None:
    hits: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        hits.append(req.url.host)
        if req.url.host == "g1":
            return httpx.Response(503)
        return httpx.Response(200, json={"injection": 0.8, "unsafe": 0.0, "model": "gg"})

    c = HttpGuardClient(["http://g1", "http://g2"], transport=httpx.MockTransport(h))
    assert c.classify("t").injection == 0.8
    c.classify("t")
    assert hits == ["g1", "g2"]  # second call served from cache


def test_http_guard_all_down_and_bad_scores() -> None:
    c = HttpGuardClient(
        ["http://g1"],
        fallback="http://fb",
        transport=httpx.MockTransport(lambda _: httpx.Response(500)),
    )
    with pytest.raises(GuardUnavailableError):
        c.classify("t")
    bad = HttpGuardClient(["http://g"], transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"injection": 7, "unsafe": 0})))  # fmt: skip
    with pytest.raises(GuardUnavailableError):
        bad.classify("t")


# ------------------------------------------------------------------ streaming


def run(sg: StreamGuard, chunks: list[str]) -> str:
    out = [piece for c in chunks for piece in sg.feed(c)]
    out += list(sg.finish())
    return "".join(out)


def test_buffer_mode_emits_nothing_until_finish() -> None:
    sg = StreamGuard("buffer", MaskMap())
    assert list(sg.feed("Hello there. ")) == []
    assert "".join(sg.finish()) == "Hello there. "


def test_chunk_mode_catches_value_split_across_chunks() -> None:
    sg = StreamGuard("chunk", MaskMap(), holdback_chars=16)
    text = run(sg, ["Sure. Contact jo", "hn@exam", "ple.com for help. Thanks. "])
    assert "john@example.com" not in text and "<EMAIL_ADDRESS_1>" in text


def test_chunk_mode_streams_progressively() -> None:
    sg = StreamGuard("chunk", MaskMap(), holdback_chars=4)
    first = list(sg.feed("One sentence here. Another sentence follows. "))
    assert first and first[0].startswith("One sentence here.")


def test_secret_in_output_stops_stream() -> None:
    with pytest.raises(OutputBlockedError):
        run(StreamGuard("buffer", MaskMap()), ["leaked AKIAABCDEFGHIJKLMNOP"])


def test_passthrough_modes_do_not_alter() -> None:
    sg = StreamGuard("passthrough_async_check", MaskMap())
    assert run(sg, ["a@x.com", " ok"]) == "a@x.com ok"
    assert sg.collected() == "a@x.com ok"


def test_ip_rule_finds_addresses_and_skips_versions_and_placeholders() -> None:
    from captain.core.guardrails.detectors import RegexPiiDetector

    d = RegexPiiDetector()

    def ips(text: str) -> list[str]:
        return [text[s.start : s.end] for s in d.detect(text) if s.entity == "IP_ADDRESS"]

    assert ips("api at http://10.12.3.45:8080/v1 and 192.168.1.20") == [
        "10.12.3.45",
        "192.168.1.20",
    ]
    assert ips("server 203.0.113.7.") == ["203.0.113.7"]
    assert ips("version 1.2.3.4 and v2.0.1.9 and release 3.4.5.6") == []
    assert ips("bind 0.0.0.0 or 127.0.0.1") == []
    assert ips("build 1.2.3.4.5 and 1.2.3.45678") == []


def test_aws_secret_key_is_found_only_after_the_words_secret_key() -> None:
    access = "AKIAIOSFODNN7EXAMPLE"
    secret = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # AWS's documented example key
    text = f"access key {access} and secret key {secret}. How do I fix this error?"
    spans = SecretDetector().detect(text)
    assert {s.entity for s in spans} == {"AWS_ACCESS_KEY", "AWS_SECRET_KEY"}
    found = next(s for s in spans if s.entity == "AWS_SECRET_KEY")
    assert text[found.start : found.end] == secret  # the value only, not the words before it
    for ok in (
        "aws_secret_access_key = " + secret,
        'secret_key: "' + secret + '"',
        "Secret Key is " + secret,
    ):
        assert "AWS_SECRET_KEY" in {s.entity for s in SecretDetector().detect(ok)}
    # a long random string without the words, or a hash, is not flagged
    assert SecretDetector().detect("checksum " + secret) == []
    assert SecretDetector().detect("the secret key is a 40 character value you keep private") == []


def test_whole_private_key_and_named_credentials_are_marked() -> None:
    key = (
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAxyz123abc\nghijkLMNOP\n"
        "-----END RSA PRIVATE KEY-----"
    )
    text = "here is my key:\n" + key + "\nwhy does it fail?"
    (span,) = [s for s in SecretDetector().detect(text) if s.entity == "PRIVATE_KEY"]
    assert text[span.start : span.end] == key  # header, body and footer
    cut = "-----BEGIN PRIVATE KEY-----\nMIIEowIBAAKCAQEAxyz123abcdefg\nhijklmnop0123456789"
    (span,) = [s for s in SecretDetector().detect(cut) if s.entity == "PRIVATE_KEY"]
    assert "hijklmnop0123456789" in cut[span.start : span.end]  # no footer: body still masked
    value = "8f14e45fceea167a5a36dedd4bea2543"
    for line in (f"api_key = {value}", f'"access_token": "{value}"', f"CLIENT_SECRET={value}"):
        found = [s for s in SecretDetector().detect(line) if s.entity == "NAMED_SECRET"]
        assert [line[s.start : s.end] for s in found] == [value]
    for harmless in ("api_key = YOUR_API_KEY_HERE", "the api key is required", "token = None"):
        assert SecretDetector().detect(harmless) == []


def test_guard_reads_neither_instructions_nor_replies_nor_earlier_turns() -> None:
    seen: list[str] = []

    class Spy:
        def classify(self, text: str) -> GuardScore:
            seen.append(text)
            return GuardScore(0.0, 0.0, "spy")

    contents = [
        ContentRef(text="system prompt", role="system"),
        ContentRef(text="earlier question", role="user"),
        ContentRef(text="earlier tool result", role="tool", trusted=False),
        ContentRef(text="reply", role="assistant"),
        ContentRef(text="indexed document", role="system", trusted=False),
        ContentRef(text="latest question", role="user"),
        ContentRef(text="new tool result", role="tool", trusted=False),
    ]
    GuardrailService(Spy()).inspect(contents, RiskTier.TIER_1)
    assert seen == ["indexed document", "latest question", "new tool result"]


# Made-up values in the shape of real settings-file secrets.
_TOKEN = "Zq3xT9vB2mK7pL4nR8wY1cD6fH0jS5uA-eG_iO2kQXz"  # noqa: S105


@pytest.mark.parametrize(
    "text",
    [
        f"CAPTAIN_DEV_ADMIN_TOKEN={_TOKEN}",
        "CAPTAIN_SECRETS_KEY=hex:" + "ab12cd34" * 8,
        "CAPTAIN_KEY_PEPPER=" + "f1d8" * 16,
        f'"client_secret": "{_TOKEN[:30]}"',
        "CAPTAIN_PROVIDER_KEY_OPENAI=Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0Uv1",
        f"just the token on its own line: {_TOKEN}",
    ],
)
def test_settings_file_secrets_are_found(text: str) -> None:
    assert SecretDetector().detect(text)


@pytest.mark.parametrize(
    "text",
    [
        "CAPTAIN_LEDGER_KEY_ID=dev-ledger-1",
        "CAPTAIN_OPA_URL=http://127.0.0.1:8181",
        "TOKEN_URL=https://login.example.com/oauth2/v2.0/token",
        "API_TOKEN=${API_TOKEN_FROM_VAULT_SERVICE}",
        "max_tokens=4096",
        "primary_key=a1b2c3d4e5f6g7h8i9j0",
        "commit 4f2a9c1e8b7d3a6f5e0c9b8a7d6e5f4a3b2c1d0e is merged",
        "sha256 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        "class AbstractSingletonProxyFactoryBeanImplementationV2Handler",
    ],
)
def test_ordinary_settings_and_hashes_are_not_secrets(text: str) -> None:
    assert not SecretDetector().detect(text)
