"""SAML sign-in (admin_saml.py), against responses these tests sign themselves.

This proves the checks, NOT interoperability with a real identity provider."""

# ruff: noqa: E501, S320
from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("signxml")
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from lxml import etree  # noqa: E402
from signxml import XMLSigner, methods  # noqa: E402

from captain.api.admin_saml import NS, SamlConfig, SamlService, saml_mapping  # noqa: E402
from captain.api.admin_sso import SsoError  # noqa: E402
from captain.api.state import InMemoryStateStore  # noqa: E402

ACS = "https://console.abc.example/admin/v1/auth/saml/acs"
IDP = "https://idp.abc.example/entity"
SP = "https://console.abc.example/saml"


def make_key() -> tuple[Any, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp")])
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(days=1))
        .not_valid_after(datetime.now(UTC) + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    return key, cert.public_bytes(serialization.Encoding.PEM).decode()


KEY, CERT = make_key()
OTHER_KEY, OTHER_CERT = make_key()


class Clock:
    t = datetime(2026, 12, 20, 10, 0, tzinfo=UTC).timestamp()

    def __call__(self) -> float:
        return self.t


def service(clock: Clock | None = None) -> tuple[SamlService, InMemoryStateStore, Clock]:
    clock = clock or Clock()
    cfg = SamlConfig(IDP, "https://idp.abc.example/sso", CERT, SP, ACS,
                     group_roles={"captain-admins": ("org-admin",)})  # fmt: skip
    store = InMemoryStateStore(ttl_s=3600)
    return SamlService(cfg, saml_mapping(cfg, None), store, clock), store, clock


def request_id(svc: SamlService) -> str:
    url, sealed = svc.start()
    assert sealed == "" and url.startswith("https://idp.abc.example/sso?SAMLRequest=")
    return parse_qs(urlparse(url).query)["RelayState"][0]


def iso(clock: Clock, plus: int = 0) -> str:
    return datetime.fromtimestamp(clock.t + plus, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def assertion_xml(rid: str, clock: Clock, **o: Any) -> str:
    groups = "".join(
        f"<saml:AttributeValue>{g}</saml:AttributeValue>"
        for g in o.get("groups", ["captain-admins"])
    )
    return (
        f'<saml:Assertion xmlns:saml="{NS["saml"]}" ID="{o.get("aid", "_a1")}" Version="2.0" '
        f'IssueInstant="{iso(clock)}"><saml:Issuer>{o.get("issuer", IDP)}</saml:Issuer>'
        f'<saml:Subject><saml:NameID>{o.get("who", "asha@abc.example")}</saml:NameID>'
        '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml:SubjectConfirmationData Recipient="{o.get("recipient", ACS)}" '
        f'NotOnOrAfter="{iso(clock, o.get("ttl", 300))}" InResponseTo="{rid}"/>'
        "</saml:SubjectConfirmation></saml:Subject>"
        f'<saml:Conditions NotBefore="{iso(clock, -5)}" NotOnOrAfter="{iso(clock, o.get("ttl", 300))}">'
        f'<saml:AudienceRestriction><saml:Audience>{o.get("aud", SP)}</saml:Audience>'
        "</saml:AudienceRestriction></saml:Conditions>"
        f'<saml:AttributeStatement><saml:Attribute Name="groups">{groups}</saml:Attribute>'
        "</saml:AttributeStatement></saml:Assertion>"
    )


def response(rid: str, clock: Clock, sign: str = "response", key: Any = KEY, **o: Any) -> str:
    """sign: response | assertion | none"""
    a = etree.fromstring(assertion_xml(rid, clock, **o))
    r = etree.fromstring(
        f'<samlp:Response xmlns:samlp="{NS["samlp"]}" xmlns:saml="{NS["saml"]}" ID="_r1" '
        f'Version="2.0" InResponseTo="{rid}" Destination="{o.get("dest", ACS)}">'
        f'<samlp:Status><samlp:StatusCode Value="{o.get("status", "urn:oasis:names:tc:SAML:2.0:status:Success")}"/>'
        "</samlp:Status></samlp:Response>"
    )
    algo, digest = "rsa-sha256", "sha256"

    def sign_it(el: Any) -> Any:
        return XMLSigner(method=methods.enveloped, signature_algorithm=algo,
                         digest_algorithm=digest, c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#"
                         ).sign(el, key=key, cert=CERT if key is KEY else OTHER_CERT,
                                reference_uri=el.get("ID"), id_attribute="ID")  # fmt: skip

    if sign == "assertion":
        a = sign_it(a)
    r.append(a)
    if sign == "response":
        r = sign_it(r)
    return etree.tostring(r).decode()


def post(xml: str) -> dict[str, str]:
    return {"SAMLResponse": base64.b64encode(xml.encode()).decode()}


def refused(svc: SamlService, xml: str, code: str | None = None) -> str:
    with pytest.raises(SsoError) as e:
        svc.finish_post(post(xml))
    if code:
        assert e.value.code == code
    return str(e.value)


def test_a_good_signed_response_signs_the_person_in() -> None:
    svc, _, clock = service()
    for sign in ("response", "assertion"):
        rid = request_id(svc)
        actor, sid, csrf, test = svc.finish_post(post(response(rid, clock, sign, aid=f"_{sign}")))
        assert actor.id == "asha@abc.example" and "org-admin" in actor.roles and not test
        assert sid and csrf and svc.sessions.get(sid) is not None


def test_a_test_sign_in_opens_no_session() -> None:
    svc, _, clock = service()
    url, _ = svc.start(test=True)
    rid = parse_qs(urlparse(url).query)["RelayState"][0]
    actor, sid, csrf, test = svc.finish_post(post(response(rid, clock)))
    assert test and sid == "" and csrf == "" and "org-admin" in actor.roles


def test_unsigned_or_wrongly_signed_responses_are_refused() -> None:
    svc, _, clock = service()
    refused(svc, response(request_id(svc), clock, "none"))
    refused(svc, response(request_id(svc), clock, "response", key=OTHER_KEY))
    # SHA-1 signatures are refused by the library's default settings (it will not even sign them)


def test_what_the_signature_does_not_cover_is_never_read() -> None:
    svc, _, clock = service()
    rid = request_id(svc)
    signed = etree.fromstring(response(rid, clock, "assertion", who="asha@abc.example"))
    evil = etree.fromstring(assertion_xml(rid, clock, aid="_evil", who="boss@abc.example"))
    signed.insert(1, evil)  # an unsigned assertion put in front of the signed one
    actor, *_ = svc.finish_post(post(etree.tostring(signed).decode()))
    assert actor.id == "asha@abc.example"  # the signed one, not the one in front
    # a signed RESPONSE holding two assertions is refused
    rid = request_id(svc)
    r = etree.fromstring(response(rid, clock, "none"))
    r.append(etree.fromstring(assertion_xml(rid, clock, aid="_second")))
    signed_r = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256",
                         digest_algorithm="sha256").sign(r, key=KEY, cert=CERT,
                                                         reference_uri="_r1", id_attribute="ID")  # fmt: skip
    refused(svc, etree.tostring(signed_r).decode())


@pytest.mark.parametrize("override", [
    {"issuer": "https://evil.example"}, {"aud": "https://other-service"},
    {"recipient": "https://evil.example/acs"}, {"dest": "https://evil.example/acs"},
    {"ttl": -3600}, {"status": "urn:oasis:names:tc:SAML:2.0:status:Requester"},
])  # fmt: skip
def test_a_response_that_fails_any_check_is_refused(override: dict[str, Any]) -> None:
    svc, _, clock = service()
    refused(svc, response(request_id(svc), clock, **override))


def test_a_response_works_once_and_only_for_a_request_we_made() -> None:
    svc, _, clock = service()
    rid = request_id(svc)
    xml = response(rid, clock)
    svc.finish_post(post(xml))
    refused(svc, xml, "state")  # replayed
    refused(svc, response("_never-asked", clock), "state")  # IdP-initiated / forged
    expired = request_id(svc)
    clock.t += 700  # past the login's own time limit
    refused(svc, response(expired, clock, ttl=900), "state")


def test_a_second_assertion_id_is_a_replay_even_for_a_new_request() -> None:
    svc, _, clock = service()
    svc.finish_post(post(response(request_id(svc), clock, aid="_same")))
    refused(svc, response(request_id(svc), clock, aid="_same"), "state")


def test_doctype_and_garbage_are_refused_before_parsing() -> None:
    svc, _, clock = service()
    xml = '<!DOCTYPE r [<!ENTITY x "y">]>' + response(request_id(svc), clock)
    refused(svc, xml)
    with pytest.raises(SsoError):
        svc.finish_post({"SAMLResponse": "not base64!!"})
    with pytest.raises(SsoError):
        svc.finish_post({})


def test_nobody_without_a_mapped_group_gets_in() -> None:
    svc, _, clock = service()
    refused(svc, response(request_id(svc), clock, groups=["other"]), "no_role")


def test_the_settings_are_checked() -> None:
    for bad in (
        {"idp_sso_url": "http://idp.example/sso"}, {"acs_url": "http://console.example/acs"},
        {"idp_cert_pem": "nope"}, {"idp_entity_id": ""},
    ):  # fmt: skip
        args: dict[str, Any] = {"idp_entity_id": IDP, "idp_sso_url": "https://i/sso",
                                "idp_cert_pem": CERT, "sp_entity_id": SP, "acs_url": ACS}  # fmt: skip
        with pytest.raises(ValueError):
            SamlConfig(**{**args, **bad})


# ------------------------------------------------- through the console's own routes
def test_setup_test_and_sign_in_through_the_admin_api() -> None:
    from fastapi.testclient import TestClient

    from captain.api.admin_auth import ChainAuthenticator, DevTokenAuthenticator
    from captain.api.admin_http import create_admin_app
    from captain.api.admin_main import _user_lookup
    from captain.api.admin_queries import InMemoryAdminQueries
    from captain.api.org import INVITE_TTL_S, InMemoryOrganizationStore, InviteService
    from captain.api.sso_live import LiveSso
    from captain.core.secrets_store import InMemorySecretStore, LocalKeyWrapper, SecretsService
    from tests.harness.adapters import CaptainCoreHarness

    console = "https://console.abc.example"
    h = CaptainCoreHarness()
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    state = InMemoryStateStore(ttl_s=10**9)
    live = LiveSso(state, _user_lookup(h.built), secrets=secrets, console_url=console)
    invites = InviteService(InMemoryStateStore(ttl_s=INVITE_TTL_S), lambda: live.get() is not None)
    app = create_admin_app(h.built, ChainAuthenticator(DevTokenAuthenticator("d" * 40), live.bearer()),
                           InMemoryAdminQueries(h.built.infra), dev_token_enabled=True,
                           org_store=InMemoryOrganizationStore(), invites=invites, live_sso=live)  # fmt: skip

    def browser() -> TestClient:
        return TestClient(app, base_url=console, follow_redirects=False)

    token, _ = invites.create("priya@corp.example", "stixis-platform")
    b = browser()
    r = b.post("/admin/v1/auth/invite/redeem", json={"token": token})
    csrf = {"X-CSRF-Token": r.json()["csrf_token"], "Origin": console}
    body = {"provider": "saml", "idp_entity_id": IDP, "idp_sso_url": "https://idp.abc.example/sso",
            "idp_cert_pem": CERT, "group_roles": {"captain-admins": ["org-admin"]}}  # fmt: skip
    saved = b.put("/admin/v1/sso/settings", json=body, headers=csrf)
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert view["acs_url"] == f"{console}/admin/v1/auth/saml/acs" and CERT not in saved.text
    assert (
        view["draft"]["provider"] == "saml"
        and b.post("/admin/v1/sso/check", headers=csrf).json()["ok"]
    )

    def sign_in(who: str, test: bool, groups: list[str], browser_: TestClient) -> Any:
        go = browser_.get("/admin/v1/auth/login" + ("?test=1" if test else ""))
        assert go.status_code == 303 and go.headers["location"].startswith(
            "https://idp.abc.example/sso?"
        )
        rid = parse_qs(urlparse(go.headers["location"]).query)["RelayState"][0]
        svc = live.draft() if test else live.get()
        assert svc is not None
        c = Clock()
        c.t = svc._now()  # noqa: SLF001 - the service's own clock
        xml = response(rid, c, who=who, groups=groups, aid=f"_{who}{test}")
        form = "SAMLResponse=" + base64.b64encode(xml.encode()).decode().replace(
            "+", "%2B"
        ).replace("=", "%3D")
        return browser_.post("/admin/v1/auth/saml/acs", content=form + f"&RelayState={rid}",
                             headers={"content-type": "application/x-www-form-urlencoded"})  # fmt: skip

    # A test as someone who would not be an org admin does not count.
    assert (
        sign_in("ravi@corp.example", True, ["captain-admins-not"], b).headers["location"]
        == "/setup?sso_test=no_role"
    )
    done = sign_in("priya@corp.example", True, ["captain-admins"], b)
    assert done.headers["location"] == "/setup?sso_test=ok"
    assert not any(c.startswith("captain_session=") for c in done.headers.get_list("set-cookie"))
    assert b.post("/admin/v1/sso/turn-on", headers=csrf).json()["on"] is True
    s = browser()
    ok = sign_in("priya@corp.example", False, ["captain-admins"], s)
    assert ok.headers["location"] == "/" and any(
        "captain_session" in c for c in ok.headers.get_list("set-cookie")
    )
    assert "org-admin" in s.get("/admin/v1/me").json()["roles"]
    # A forged post, with no request of ours behind it, is refused.
    forged = browser().post("/admin/v1/auth/saml/acs", content="SAMLResponse=AAAA&RelayState=_nope",
                            headers={"content-type": "application/x-www-form-urlencoded"})  # fmt: skip
    assert forged.headers["location"] == "/?sso_error=state"
