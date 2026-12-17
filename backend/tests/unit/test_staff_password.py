"""Stixis staff: added with name, mobile, password and one of two roles, and signed in with
the password. The visitor role only looks."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.api.admin_http import create_admin_app
from captain.api.admin_org import LOGINS_FAILED_PER_EMAIL
from captain.api.admin_queries import InMemoryAdminQueries
from captain.api.controlplane import InMemoryCompanyStore
from captain.api.org import INVITE_TTL_S, InMemoryOrganizationStore, InviteService
from captain.api.state import InMemoryStateStore
from captain.core.admin import AdminActor
from captain.core.decision_api import AuthenticationError
from captain.core.identity.passwords import hash_password, password_problem, verify_password
from tests.harness.adapters import CaptainCoreHarness

BOSS = "b" * 40
GOOD = "Correct-horse-9battery"


class StaticAuth:
    def __init__(self, tokens: dict[str, AdminActor]) -> None:
        self.tokens = tokens

    def authenticate(self, token: str, client_host: str | None) -> AdminActor:
        if token not in self.tokens:
            raise AuthenticationError("invalid admin token")
        return self.tokens[token]


class Env:
    def __init__(self, stixis: bool = True) -> None:
        self.h = CaptainCoreHarness()
        self.invites = InviteService(InMemoryStateStore(ttl_s=INVITE_TTL_S * 2), lambda: False)
        self.app = create_admin_app(
            self.h.built,
            StaticAuth({BOSS: AdminActor("boss@stixis.example", frozenset({"platform-admin"}))}),
            InMemoryAdminQueries(self.h.built.infra),
            org_store=InMemoryOrganizationStore(),
            invites=self.invites,
            companies=InMemoryCompanyStore() if stixis else None,
        )
        self.c = TestClient(self.app)

    def events(self, kind: str) -> list[dict[str, object]]:
        self.h.core.m.ledger.write_pending()
        return [
            dict(e.body.get("details") or {})
            for e in self.h.built.infra.ledger_store.entries()
            if e.body.get("event_type") == kind
        ]


def H() -> dict[str, str]:  # noqa: N802
    return {"Authorization": f"Bearer {BOSS}"}


def sign_in(c: TestClient, password: str, email: str = "ravi.k@stixis.example") -> Any:
    return c.post("/admin/v1/auth/password", json={"email": email, "password": password})


def staff(role: str = "visitor", **over: object) -> dict[str, object]:
    return {
        "email": "Ravi.K@Stixis.example",
        "first_name": "Ravi",
        "last_name": "Kumar",
        "mobile": "+91 98765 43210",
        "password": GOOD,
        "roles": [role],
        **over,
    }


@pytest.fixture
def env() -> Env:
    return Env()


# ---------------------------------------------------------------- passwords
def test_password_hash_is_salted_and_verifies_only_the_right_password() -> None:
    a, b = hash_password(GOOD), hash_password(GOOD)
    assert a != b and GOOD not in a  # a different salt every time; no plain text
    assert verify_password(GOOD, a) and verify_password(GOOD, b)
    assert not verify_password(GOOD + "x", a)
    assert not verify_password(GOOD, None) and not verify_password(GOOD, "garbage")


def test_password_rules() -> None:
    assert password_problem(GOOD) is None
    assert "at least 6" in (password_problem("ab1") or "")
    assert "letter" in (password_problem("1234567890123") or "")
    assert "number" in (password_problem("onlyletterspassword") or "")


# ------------------------------------------------------------------- adding
def test_add_staff_keeps_names_mobile_and_never_returns_the_password(env: Env) -> None:
    r = env.c.post("/admin/v1/users", json=staff("platform-admin"), headers=H())
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["email"] == "ravi.k@stixis.example" and u["name"] == "Ravi Kumar"
    assert (u["first_name"], u["last_name"], u["mobile"]) == ("Ravi", "Kumar", "+91 98765 43210")
    assert u["roles"] == ["platform-admin"] and u["has_password"] is True
    assert GOOD not in r.text and "password_hash" not in r.text
    listed = env.c.get("/admin/v1/users", headers=H()).json()
    assert GOOD not in str(listed) and "scrypt" not in str(listed)
    ev = env.events("user.changed")[-1]
    assert ev["password"] == "set" and GOOD not in str(env.events("user.changed"))


@pytest.mark.parametrize("missing", ["first_name", "last_name", "mobile", "password"])
def test_every_staff_field_is_required(env: Env, missing: str) -> None:
    body = staff()
    del body[missing]
    r = env.c.post("/admin/v1/users", json=body, headers=H())
    assert r.status_code == 400 and missing.replace("_", " ") in r.text


def test_staff_role_is_exactly_platform_admin_or_visitor(env: Env) -> None:
    for roles in ([], ["viewer"], ["platform-admin", "visitor"]):
        r = env.c.post("/admin/v1/users", json=staff(roles=roles), headers=H())
        assert r.status_code in (400, 403), roles  # 403: a role the admin does not hold


def test_weak_password_and_bad_mobile_are_refused(env: Env) -> None:
    assert (
        env.c.post("/admin/v1/users", json=staff(password="ab1"), headers=H()).status_code == 422
    )
    assert env.c.post("/admin/v1/users", json=staff(mobile="abc"), headers=H()).status_code == 422


def test_a_company_install_does_not_take_passwords() -> None:
    env = Env(stixis=False)
    body = {"email": "p@corp.example", "name": "Pat", "password": GOOD, "roles": []}
    assert env.c.post("/admin/v1/users", json=body, headers=H()).status_code == 400
    assert sign_in(env.c, GOOD, "p@corp.example").status_code == 404  # fmt: skip


# ----------------------------------------------------------------- signing in
def test_staff_sign_in_with_the_password_and_get_their_own_role(env: Env) -> None:
    env.c.post("/admin/v1/users", json=staff("visitor"), headers=H())
    bad = sign_in(env.c, GOOD + "!", "ravi.k@stixis.example")
    assert bad.status_code == 401
    r = sign_in(env.c, GOOD, "RAVI.K@stixis.example")
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["roles"] == ["visitor"] and "companies:read" in me["permissions"]
    assert "companies:write" not in me["permissions"] and "users:write" not in me["permissions"]
    # The cookie now signs this client in as the visitor.
    s = env.c.get("/admin/v1/users")
    assert s.status_code == 200
    denied = env.c.post(
        "/admin/v1/users", json=staff(email="x@stixis.example"),
        headers={"x-csrf-token": me["csrf_token"]},
    )  # fmt: skip
    assert denied.status_code == 403  # a visitor adds nobody


def test_visitor_cannot_create_or_change_anything(env: Env) -> None:
    env.c.post("/admin/v1/users", json=staff("visitor"), headers=H())
    v = TestClient(env.app)
    me = sign_in(v, GOOD, "ravi.k@stixis.example").json()  # fmt: skip
    csrf = {"x-csrf-token": me["csrf_token"]}
    assert v.get("/admin/v1/companies").status_code == 200
    assert v.post("/admin/v1/companies", json={}, headers=csrf).status_code in (403, 422)
    assert v.post("/admin/v1/users", json=staff(email="z@stixis.example"), headers=csrf
                  ).status_code == 403  # fmt: skip
    assert v.put("/admin/v1/users/ravi.k@stixis.example", json={"roles": ["platform-admin"]},
                 headers=csrf).status_code == 403  # fmt: skip


def test_wrong_answers_look_the_same_and_repeated_failures_lock_for_a_while(env: Env) -> None:
    env.c.post("/admin/v1/users", json=staff(), headers=H())
    unknown = sign_in(env.c, GOOD, "no@stixis.example")
    wrong = sign_in(env.c, "Nope-nope-nope-9", "ravi.k@stixis.example")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    for _ in range(LOGINS_FAILED_PER_EMAIL):
        sign_in(env.c, "Nope-nope-nope-9", "ravi.k@stixis.example")
    locked = sign_in(env.c, GOOD, "ravi.k@stixis.example")
    assert locked.status_code == 429  # even the right password waits


def test_deactivated_staff_and_staff_without_a_password_cannot_sign_in(env: Env) -> None:
    env.c.post("/admin/v1/users", json=staff("visitor"), headers=H())
    ok = {"email": "ravi.k@stixis.example", "password": GOOD}
    assert env.c.put("/admin/v1/users/ravi.k@stixis.example", json={"active": False},
                     headers=H()).status_code == 200  # fmt: skip
    assert TestClient(env.app).post("/admin/v1/auth/password", json=ok).status_code == 401
    env.h.built.infra.identity_store.put_principal(
        __import__("dataclasses").replace(
            env.h.built.infra.identity_store.get_principal("ravi.k@stixis.example"),  # type: ignore[arg-type]
            active=True,
            password_hash=None,
        )
    )
    assert TestClient(env.app).post("/admin/v1/auth/password", json=ok).status_code == 401


def test_changing_the_password_replaces_it_and_keeps_the_rest(env: Env) -> None:
    env.c.post("/admin/v1/users", json=staff(), headers=H())
    new = "Another-Passw0rd-xyz"
    r = env.c.put("/admin/v1/users/ravi.k@stixis.example",
                  json={"password": new, "mobile": "+91 90000 11111"}, headers=H())  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["mobile"] == "+91 90000 11111" and r.json()["name"] == "Ravi Kumar"
    sign = TestClient(env.app)
    assert sign_in(sign, GOOD, "ravi.k@stixis.example").status_code == 401  # fmt: skip
    assert sign_in(sign, new, "ravi.k@stixis.example").status_code == 200  # fmt: skip
    assert env.events("user.changed")[-1]["password"] == "changed"


def test_auth_config_offers_password_only_on_the_stixis_console() -> None:
    assert Env(stixis=True).c.get("/admin/v1/auth/config").json()["password"] is True
    assert Env(stixis=False).c.get("/admin/v1/auth/config").json()["password"] is False
