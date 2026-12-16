"""Browser SSO for the Captain Console over SAML 2.0 (service-provider-initiated, web SSO).

NOT TRIED WITH A REAL IDENTITY PROVIDER. It is tested only against assertions the tests
sign themselves. Treat it as untested against Entra ID, Okta or ADFS until someone has done
a Test sign-in with one (docs/sso-setup.md). OIDC (admin_sso.py) is the proven path.

Flow:
  1. GET  /admin/v1/auth/login        build an AuthnRequest, remember its id on the server,
                                      redirect the browser to the IdP (HTTP-Redirect binding).
  2. POST /admin/v1/auth/saml/acs     the IdP posts the signed response here. Checked in full
                                      (below); then the same role mapping and server-side
                                      session as OIDC.

The login is remembered on the SERVER (by request id), not in a cookie: the IdP's POST is a
cross-site request, so a SameSite cookie would not come back with it.

What is checked, all of it, or the sign-in is refused:
  - The XML carries no DOCTYPE or entity declarations (no XXE, no entity bombs).
  - A valid XML signature from the configured IdP certificate. Only the SIGNED part is read
    afterwards, so a signature over one element cannot be used to smuggle another (wrapping).
    SHA-1 signatures are refused.
  - Status is Success; the Issuer is the configured IdP; the Destination, and the Recipient
    of the subject confirmation, are our ACS address; the audience is our entity id.
  - InResponseTo is a request WE made and has not been answered yet (one use only).
  - NotBefore / NotOnOrAfter hold, with a small allowance for clock differences.
  - The assertion id has not been seen before (a captured response cannot be replayed).

Not covered: signed AuthnRequests, encrypted assertions (ask the IdP for signed, unencrypted
assertions over HTTPS), IdP-initiated sign-in (refused: no request of ours to match),
single logout, and metadata import (the IdP's address and certificate are typed in).
"""

from __future__ import annotations

import base64
import logging
import re
import secrets
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlparse

from captain.api.admin_auth import (
    AdminSsoConfig,
    GroupsOverageError,
    NoRoleError,
    actor_from_claims,
)
from captain.api.admin_sso import SessionManager, SsoError
from captain.api.state import StateStore
from captain.core.admin import AdminActor
from captain.core.identity.oidc import IssuerConfig, is_secure_url

log = logging.getLogger("captain.admin.saml")

LOGIN_TTL_S = 600
CLOCK_SKEW_S = 120
REQUEST_KIND = "saml_authn"
SEEN_KIND = "saml_assertion"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
NS = {
    "samlp": "urn:oasis:names:tc:SAML:2.0:protocol",
    "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
}
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
_DANGEROUS = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def _import() -> Any:
    """The optional libraries (`pip install captain[saml]`)."""
    try:
        from lxml import etree  # type: ignore[import-untyped,unused-ignore]
        from signxml import XMLVerifier  # type: ignore[attr-defined,unused-ignore]
    except ImportError as e:  # pragma: no cover - depends on the install
        raise SsoError(
            "failed", "SAML needs the optional libraries: pip install 'captain[saml]'"
        ) from e
    return etree, XMLVerifier


@dataclass(frozen=True)
class SamlConfig:
    idp_entity_id: str
    idp_sso_url: str  # where the browser is sent to sign in
    idp_cert_pem: str  # the certificate the IdP signs with
    sp_entity_id: str  # our name at the IdP (the audience)
    acs_url: str  # https://<console host>/admin/v1/auth/saml/acs (register at the IdP)
    email_attribute: str = "email"
    groups_attribute: str = "groups"
    group_roles: dict[str, tuple[str, ...]] | None = None
    session_lifetime_s: int = 8 * 3600

    def __post_init__(self) -> None:
        if not is_secure_url(self.idp_sso_url):
            raise ValueError("the identity provider's sign-in address must be HTTPS")
        if not is_secure_url(self.acs_url):
            raise ValueError("the ACS address must be HTTPS (HTTP only for localhost development)")
        if "BEGIN CERTIFICATE" not in self.idp_cert_pem:
            raise ValueError("paste the identity provider's certificate (PEM)")
        if not self.idp_entity_id or not self.sp_entity_id:
            raise ValueError("the identity provider's and our entity ids are both needed")

    @property
    def secure_cookies(self) -> bool:
        return self.acs_url.startswith("https://")

    @property
    def origin(self) -> str:
        u = urlparse(self.acs_url)
        return f"{u.scheme}://{u.netloc}"


def _time(value: str | None) -> float | None:
    if not value:
        return None
    try:
        v = value.strip().replace("Z", "+00:00")
        d = datetime.fromisoformat(v)
        return (d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp()
    except ValueError:
        return None


class SamlService:
    """Same surface as SsoService where the console and routes need it."""

    kind = "saml"

    def __init__(
        self,
        cfg: SamlConfig,
        mapping: AdminSsoConfig,
        store: StateStore,
        now: Callable[[], float] = time.time,
        extra_origins: tuple[str, ...] = (),
    ) -> None:
        self.cfg, self.mapping = cfg, mapping
        self._store = store
        self._now = now
        self.sessions = SessionManager(store, cfg.session_lifetime_s, now)
        self.allowed_origins = {cfg.origin, *extra_origins}
        prefix = "__Host-" if cfg.secure_cookies else ""
        self.cookie_name = f"{prefix}captain_session"

    # ------------------------------------------------------------- step 1
    def start(self, test: bool = False) -> tuple[str, str]:
        """(IdP address with the request, ""): nothing is kept in the browser."""
        request_id = "_" + secrets.token_hex(20)
        self._store.put(
            REQUEST_KIND, request_id, "request", {"test": test, "exp": self._now() + LOGIN_TTL_S}
        )
        issued = datetime.fromtimestamp(self._now(), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        xml = (
            f'<samlp:AuthnRequest xmlns:samlp="{NS["samlp"]}" xmlns:saml="{NS["saml"]}" '
            f'ID="{request_id}" Version="2.0" IssueInstant="{issued}" '
            f'Destination="{_esc(self.cfg.idp_sso_url)}" '
            'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
            f'AssertionConsumerServiceURL="{_esc(self.cfg.acs_url)}">'
            f"<saml:Issuer>{_esc(self.cfg.sp_entity_id)}</saml:Issuer></samlp:AuthnRequest>"
        )
        raw = zlib.compress(xml.encode())[2:-4]  # raw DEFLATE, as the binding requires
        q = {"SAMLRequest": base64.b64encode(raw).decode(), "RelayState": request_id}
        sep = "&" if "?" in self.cfg.idp_sso_url else "?"
        return self.cfg.idp_sso_url + sep + urlencode(q), ""

    def peek_test(self, relay_state: str) -> bool | None:
        """Was this login started as a test? None: not one of ours (unknown, used or expired).
        Reads only; the response is checked and the request used up in `finish_post`."""
        d = self._store.get(REQUEST_KIND, relay_state, "request") if relay_state else None
        return None if d is None else bool(d.get("test"))

    # ------------------------------------------------------------- step 2
    def finish_post(
        self, form: dict[str, str], open_session: bool | None = None
    ) -> tuple[AdminActor, str, str, bool]:
        """Check the IdP's response. Returns (actor, session id, csrf, was a test)."""
        etree, verifier_cls = _import()
        try:
            xml = base64.b64decode(form.get("SAMLResponse", ""), validate=True)
        except ValueError as e:
            raise SsoError("failed", "the sign-in response is not valid") from e
        if not xml or len(xml) > 1_000_000 or _DANGEROUS.search(xml):
            raise SsoError("failed", "the sign-in response was refused")
        parser = etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
        )
        try:
            etree.fromstring(xml, parser)  # well-formed at all?
            result = verifier_cls().verify(
                xml, x509_cert=self.cfg.idp_cert_pem, parser=parser, id_attribute="ID"
            )
        except SsoError:
            raise
        except Exception as e:  # noqa: BLE001 - any signature failure is one refusal
            log.warning("SAML signature refused: %s", type(e).__name__)
            raise SsoError("failed", "the sign-in response's signature is not valid") from e
        signed = result[0].signed_xml if isinstance(result, list) else result.signed_xml
        # Only what the signature covers is read from here on.
        q = etree.QName(signed)
        if q.localname == "Response":
            response, assertions = signed, signed.findall("saml:Assertion", NS)
        elif q.localname == "Assertion":
            response, assertions = None, [signed]
        else:
            raise SsoError("failed", "the signature covers something unexpected")
        if len(assertions) != 1:
            raise SsoError("failed", "expected exactly one signed assertion")
        a = assertions[0]
        now = self._now()
        if response is not None:
            code = response.find("samlp:Status/samlp:StatusCode", NS)
            if code is None or code.get("Value") != SUCCESS:
                raise SsoError("denied", "the identity provider did not allow the sign-in")
            dest = response.get("Destination")
            if dest is not None and dest != self.cfg.acs_url:
                raise SsoError("failed", "the response was meant for another address")
        issuer = a.find("saml:Issuer", NS)
        if issuer is None or (issuer.text or "").strip() != self.cfg.idp_entity_id:
            raise SsoError("failed", "the response is from an unexpected identity provider")
        cond = a.find("saml:Conditions", NS)
        if cond is None:
            raise SsoError("failed", "the assertion has no validity conditions")
        nb, na = _time(cond.get("NotBefore")), _time(cond.get("NotOnOrAfter"))
        if na is None or now >= na + CLOCK_SKEW_S or (nb is not None and now < nb - CLOCK_SKEW_S):
            raise SsoError("failed", "the assertion is not valid now (check the clocks)")
        audiences = [
            (x.text or "").strip()
            for x in cond.findall("saml:AudienceRestriction/saml:Audience", NS)
        ]
        if self.cfg.sp_entity_id not in audiences:
            raise SsoError("failed", "the assertion was issued for another service")
        confirmation = [
            c.find("saml:SubjectConfirmationData", NS)
            for c in a.findall("saml:Subject/saml:SubjectConfirmation", NS)
            if c.get("Method") == "urn:oasis:names:tc:SAML:2.0:cm:bearer"
        ]
        data = next((c for c in confirmation if c is not None), None)
        if data is None or data.get("Recipient") != self.cfg.acs_url:
            raise SsoError("failed", "the assertion was meant for another address")
        until = _time(data.get("NotOnOrAfter"))
        if until is None or now >= until + CLOCK_SKEW_S:
            raise SsoError("failed", "the sign-in has expired; try again")
        in_reply_to = data.get("InResponseTo") or ""
        if response is not None and response.get("InResponseTo") not in (None, in_reply_to):
            raise SsoError("failed", "the response answers a different request")
        pending = self._store.get(REQUEST_KIND, in_reply_to, "request") if in_reply_to else None
        # One use: whoever deletes it first wins; a replay finds nothing.
        if (
            pending is None
            or pending["exp"] <= now
            or not self._store.delete(REQUEST_KIND, in_reply_to)
        ):
            raise SsoError("state", "this sign-in was not started here, or was already used")
        assertion_id = a.get("ID") or ""
        if not assertion_id or not self._store.claim(SEEN_KIND, assertion_id, "seen", {"at": now}):
            raise SsoError("state", "this assertion was already used")
        test = bool(pending.get("test"))
        claims = self._claims(a)
        try:
            actor = actor_from_claims(self.mapping, claims)
        except GroupsOverageError as e:
            raise SsoError("groups_overage", str(e)) from e
        except NoRoleError as e:
            raise SsoError("no_role", str(e)) from e
        if test or open_session is False:
            return actor, "", "", test
        sid, csrf = self.sessions.create(actor)
        return actor, sid, csrf, test

    def _claims(self, assertion: Any) -> dict[str, Any]:
        attrs: dict[str, list[str]] = {}
        for at in assertion.findall("saml:AttributeStatement/saml:Attribute", NS):
            vals = [(v.text or "").strip() for v in at.findall("saml:AttributeValue", NS)]
            attrs.setdefault(at.get("Name") or "", []).extend(v for v in vals if v)
        name_id = assertion.find("saml:Subject/saml:NameID", NS)
        subject = (name_id.text or "").strip() if name_id is not None else ""
        email = (attrs.get(self.cfg.email_attribute) or [""])[0] or (
            subject if "@" in subject else ""
        )
        who = email or subject
        if not who:
            raise SsoError("failed", "the assertion does not say who signed in")
        return {
            "sub": subject or who,
            "email": email or None,
            "preferred_username": who,
            "groups": attrs.get(self.cfg.groups_attribute, []),
        }

    # ------------------------------------------------------------- shared
    def check_csrf(self, method: str, headers: Any, expected: str) -> None:
        from captain.api.admin_sso import CsrfError

        if method in SAFE_METHODS:
            return
        import hmac

        if not hmac.compare_digest(headers.get("x-csrf-token", ""), expected):
            raise CsrfError("missing or invalid CSRF token")
        origin = headers.get("origin")
        if origin is not None and origin not in self.allowed_origins:
            raise CsrfError("request origin is not allowed")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def saml_mapping(c: SamlConfig, user_lookup: Any) -> AdminSsoConfig:
    return AdminSsoConfig(
        IssuerConfig(c.idp_entity_id, c.sp_entity_id, ""),
        roles_claim="groups",
        name_claim="preferred_username",
        group_roles={g: tuple(r) for g, r in (c.group_roles or {}).items()},
        user_lookup=user_lookup,
    )
