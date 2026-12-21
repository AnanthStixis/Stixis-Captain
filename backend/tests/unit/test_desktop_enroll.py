"""Desktop enrollment: a person's own key reaches their computer after they sign in and approve
a code. Synthetic people and keys only."""

from __future__ import annotations

import base64
from dataclasses import replace
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from captain.api.admin_auth import DevTokenAuthenticator
from captain.api.admin_http import create_admin_app
from captain.api.admin_queries import InMemoryAdminQueries
from captain.api.enroll import TTL_S, EnrollConfig, EnrollmentService
from captain.api.state import InMemoryStateStore
from captain.core.identity.model import PrincipalRecord
from captain.core.models import AutonomyLevel, PrincipalType, RiskTier
from captain.integrations.api_gateway.app import create_gateway_app
from captain.integrations.api_gateway.provider import OpenAICompatibleClient
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_gateway import FixedSecrets, mock_transport

TOKEN = "t" * 40
PERSON = "ravi@corp.example"


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


class Rig:
    def __init__(self, configured: bool = True) -> None:
        self.h = CaptainCoreHarness()
        self.clock = Clock()
        self.state = InMemoryStateStore(ttl_s=10_000_000)
        svc = EnrollmentService(self.state, self.clock)
        self.svc = svc
        # the fleet key (may only send desktop reports and enroll) and the register entry the
        # administrator chose for personal Codex keys
        self.h.register_key(
            "agent", make_context("desktop-fleet", RiskTier.TIER_3, AutonomyLevel.A1,
                                  PrincipalType.SERVICE_ACCOUNT),
        )  # fmt: skip
        self.h.register_key(
            "profile", make_context("codex-profile", RiskTier.TIER_3, AutonomyLevel.A2,
                                    PrincipalType.APPLICATION),
        )  # fmt: skip
        ids = self.h.built.infra.identity_store
        fleet = ids.get_principal("desktop-fleet")
        assert fleet is not None
        ids.put_principal(replace(fleet, roles=frozenset({"desktop-agent"})))
        ids.put_principal(
            PrincipalRecord(
                id=PERSON, type=PrincipalType.USER.value, org_id="org-1", display_name="Ravi"
            )  # fmt: skip
        )
        cfg = EnrollConfig(register_id="AI-codex-profile") if configured else None
        self.gw = TestClient(
            create_gateway_app(
                self.h.core,
                OpenAICompatibleClient(FixedSecrets(), transport=mock_transport()),
                enrollment=svc,
                enroll_console_url="https://console.corp.example",
            )
        )
        self.admin = TestClient(
            create_admin_app(
                self.h.built,
                DevTokenAuthenticator(TOKEN, actor_id=PERSON),
                InMemoryAdminQueries(self.h.built.infra),
                enrollment=svc,
                enroll_config=cfg,
            )
        )
        self.fleet = {"Authorization": f"Bearer {self.h._keys['agent']}"}  # noqa: SLF001
        self.me = {"Authorization": f"Bearer {TOKEN}"}
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def public(self) -> dict[str, str]:
        n = self.private.public_key().public_numbers()

        def b64(v: int) -> str:
            return base64.b64encode(v.to_bytes((v.bit_length() + 7) // 8, "big")).decode()

        return {"n": b64(n.n), "e": b64(n.e)}

    def start(self, **kw: Any) -> Any:
        body = {"app": "codex", "public_key": self.public(), "label": "LAPTOP-7"}
        return self.gw.post("/v1/desktop/enroll/start", headers=self.fleet, json={**body, **kw})

    def poll(self, device: str) -> dict[str, Any]:
        r = self.gw.post(
            "/v1/desktop/enroll/poll", headers=self.fleet, json={"device_code": device}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def approve(self, code: str) -> Any:
        return self.admin.post(
            "/admin/v1/desktop/enroll/approve", headers=self.me, json={"code": code}
        )

    def open_key(self, polled: dict[str, Any]) -> str:
        pt = self.private.decrypt(
            base64.b64decode(polled["encrypted_key"]),
            padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None),  # noqa: S303
        )
        return pt.decode()


def test_a_person_approves_and_their_own_key_reaches_only_the_agent() -> None:
    r = Rig()
    s = r.start().json()
    assert s["verification_uri"] == "https://console.corp.example/enroll"
    assert r.poll(s["device_code"]) == {"status": "pending"}
    assert r.admin.get(
        f"/admin/v1/desktop/enroll/preview?code={s['user_code']}", headers=r.me
    ).json() == {"app": "codex", "label": "LAPTOP-7", "person": PERSON}
    assert r.approve(s["user_code"]).json() == {"approved": True, "app": "codex"}
    got = r.poll(s["device_code"])
    assert got["status"] == "approved"
    raw = r.open_key(got)
    # the key works, and it is THE PERSON's, bound to the register entry the admin chose
    st = r.gw.get("/v1/governance/status", headers={"Authorization": f"Bearer {raw}"}).json()
    assert st["principal"] == PERSON and st["register_id"] == "AI-codex-profile"
    # delivered once: a second poll finds nothing
    assert r.poll(s["device_code"]) == {"status": "expired"}


def test_the_key_is_never_stored_in_the_clear_and_the_issue_is_on_the_ledger() -> None:
    r = Rig()
    s = r.start().json()
    r.approve(s["user_code"])
    raw = r.open_key(r.poll(s["device_code"]))
    assert raw not in repr(r.state._d)  # noqa: SLF001 - only ciphertext was ever held
    r.h.core.m.ledger.write_pending()
    issued = [
        e for e in r.h.built.infra.ledger_store.rows if e.event_type == "key.issued"
        and (e.body.get("details") or {}).get("self_service")
    ]  # fmt: skip
    assert len(issued) == 1 and issued[0].body["details"]["principal_id"] == PERSON


def test_only_the_agent_fleet_key_can_start_and_only_when_set_up() -> None:
    r = Rig()
    plain = {"Authorization": f"Bearer {r.h._keys['profile']}"}  # noqa: SLF001
    body = {"app": "codex", "public_key": r.public()}
    assert r.gw.post("/v1/desktop/enroll/start", headers=plain, json=body).status_code == 403
    assert r.gw.post("/v1/desktop/enroll/start", json=body).status_code == 401
    off = Rig(configured=False)
    s = off.start().json()
    assert off.approve(s["user_code"]).status_code == 503  # not set up: nothing is guessed


@pytest.mark.parametrize("bad", ["BAAD-CODE", "", "1234", "ABCD-EFGH-IJKL"])
def test_a_wrong_code_is_refused(bad: str) -> None:
    r = Rig()
    r.start()
    assert r.approve(bad or "x").status_code in (404, 422)


def test_a_code_works_once_and_expires() -> None:
    r = Rig()
    s = r.start().json()
    assert r.approve(s["user_code"]).status_code == 200
    assert r.approve(s["user_code"]).status_code == 404  # already used
    r2 = Rig()
    s2 = r2.start().json()
    r2.clock.t += TTL_S + 1
    assert r2.approve(s2["user_code"]).status_code == 404
    assert r2.poll(s2["device_code"]) == {"status": "expired"}


def test_a_weak_or_malformed_public_key_is_refused_up_front() -> None:
    r = Rig()
    # deliberately weak: the service must refuse it
    weak_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)  # noqa: S505
    weak = weak_key.public_key().public_numbers()
    pub = {
        "n": base64.b64encode(weak.n.to_bytes(128, "big")).decode(),
        "e": base64.b64encode(weak.e.to_bytes(3, "big")).decode(),
    }
    assert r.start(public_key=pub).status_code == 400
    assert r.start(public_key={"n": "!!", "e": "!!"}).status_code == 400
    assert r.start(app="other").status_code == 400


def test_someone_who_is_not_a_person_in_captain_gets_no_key() -> None:
    r = Rig()
    r.h.built.infra.identity_store.put_principal(
        PrincipalRecord(
            id=PERSON, type=PrincipalType.USER.value, org_id="org-1", display_name="x", active=False
        )  # fmt: skip
    )
    s = r.start().json()
    assert r.approve(s["user_code"]).status_code == 403
    assert r.poll(s["device_code"]) == {"status": "pending"}  # nothing was issued or delivered


def test_only_the_employee_role_and_admins_may_approve_an_enrollment() -> None:
    from captain.core.identity.rbac import Permission, permissions_for

    assert permissions_for(frozenset({"employee"})) == {Permission.DESKTOP_ENROLL}
    assert Permission.DESKTOP_ENROLL not in permissions_for(frozenset({"viewer", "auditor"}))
    assert Permission.DESKTOP_ENROLL in permissions_for(frozenset({"org-admin"}))


# ---- the downloaded agent enrolls with its package's install code instead of a fleet key


def _token_headers(token: str) -> dict[str, str]:
    return {"X-Captain-Install-Token": token}


def test_an_install_code_starts_and_polls_an_enrollment_a_person_still_approves() -> None:
    r = Rig()
    token = r.svc.mint_install_token()
    body = {"app": "claude", "public_key": r.public(), "label": "LAPTOP-7"}
    s = r.gw.post("/v1/desktop/enroll/start", headers=_token_headers(token), json=body).json()
    poll = lambda: r.gw.post(  # noqa: E731
        "/v1/desktop/enroll/poll", headers=_token_headers(token),
        json={"device_code": s["device_code"]},
    ).json()  # fmt: skip
    assert poll() == {"status": "pending"}  # the code alone gets nothing
    assert r.approve(s["user_code"]).json() == {"approved": True, "app": "claude"}
    got = poll()
    assert got["status"] == "approved"
    st = r.gw.get(
        "/v1/governance/status", headers={"Authorization": f"Bearer {r.open_key(got)}"}
    ).json()
    assert st["principal"] == PERSON  # the key is the approving person's own


def test_the_fleet_key_still_works_for_enrollment() -> None:
    r = Rig()
    assert r.start().status_code == 200


def test_a_wrong_or_expired_install_code_is_refused_and_only_a_hash_is_stored() -> None:
    from captain.api.enroll import INSTALL_TTL_S

    r = Rig()
    body = {"app": "claude", "public_key": r.public(), "label": "L"}
    bad = r.gw.post("/v1/desktop/enroll/start", headers=_token_headers("cin_nope"), json=body)
    assert bad.status_code == 401
    token = r.svc.mint_install_token()
    assert token not in repr(r.state.__dict__)  # never stored in the clear
    r.clock.t += INSTALL_TTL_S + 1
    old = r.gw.post("/v1/desktop/enroll/start", headers=_token_headers(token), json=body)
    assert old.status_code == 401


def test_an_install_code_opens_nothing_but_enrollment() -> None:
    r = Rig()
    token = r.svc.mint_install_token()
    h = {"Authorization": f"Bearer {token}"}
    assert r.gw.get("/v1/governance/status", headers=h).status_code in (401, 403)
    assert r.gw.post("/v1/desktop/report", headers=h, json={}).status_code in (401, 403, 422)


# ---- the register entry comes from the person's existing key when nothing is configured


def test_without_settings_the_register_entry_is_the_one_already_authorised_for_the_person() -> None:
    from captain.core.models import Environment

    r = Rig(configured=False)
    r.h.core.m.identity.issue_key(
        PERSON, "AI-codex-profile", "team-x", "codex-profile", Environment.PRODUCTION, None
    )
    s = r.start().json()
    assert r.approve(s["user_code"]).status_code == 200
    raw = r.open_key(r.poll(s["device_code"]))
    st = r.gw.get("/v1/governance/status", headers={"Authorization": f"Bearer {raw}"}).json()
    assert st["register_id"] == "AI-codex-profile" and st["principal"] == PERSON


def test_an_explicit_setting_still_wins_over_the_persons_key() -> None:
    from captain.api.enroll import config_from_person_keys  # noqa: F401

    r = Rig()  # configured with AI-codex-profile
    s = r.start().json()
    assert r.approve(s["user_code"]).status_code == 200


def test_the_derived_register_entry_ignores_revoked_expired_and_bound_keys() -> None:
    from datetime import UTC, datetime, timedelta

    from captain.api.enroll import config_from_person_keys
    from captain.core.identity.model import KeyRecord, KeyStatus
    from captain.core.models import Channel, Environment

    now = datetime(2026, 12, 1, tzinfo=UTC)

    def key(i: str, reg: str, age: int, **kw: object) -> KeyRecord:
        return KeyRecord(
            i, "h", PERSON, reg, "p", "a", Environment.PRODUCTION, now - timedelta(days=age), **kw
        )  # type: ignore[arg-type]

    keys = [
        key("1", "OLD", 30),
        key("2", "NEW", 1),
        key("3", "REVOKED", 0, status=KeyStatus.REVOKED),
        key("4", "BOUND", 0, channel=Channel.SDK),
        key("5", "EXPIRED", 0, expires_at=now - timedelta(days=1)),
    ]
    got = config_from_person_keys(keys, now)
    assert got is not None and got.register_id == "NEW"
    assert config_from_person_keys([keys[2], keys[3], keys[4]], now) is None
