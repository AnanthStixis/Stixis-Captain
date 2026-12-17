"""Stixis control plane and the platform endpoints on a client install (plan step 5).
Two separate Captains in one test: Stixis's (companies) and a client's (bootstrap/summary)."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from captain.api.admin_platform import install_platform_routes
from captain.api.admin_queries import InMemoryAdminQueries
from captain.api.controlplane import InMemoryCompanyStore, install_controlplane_routes
from captain.api.org import InMemoryOrganizationStore, InviteService, Organization
from captain.api.state import InMemoryStateStore
from captain.core.admin import AdminActor
from captain.core.identity.rbac import ROLE_PERMISSIONS, Permission, PermissionDenied
from captain.core.ledger.service import InMemoryLedgerStore
from captain.core.secrets_store import InMemorySecretStore, LocalKeyWrapper, SecretsService
from captain.tenant_destroy import NothingRemoved
from tests.harness.adapters import CaptainCoreHarness

INSTALL = "http://127.0.0.1:9100"
NEW = {
    "code": "abc",
    "details": {"company_name": "ABC Pvt Ltd", "legal_name": "ABC Private Limited",
                "domains": ["abc.example"], "country": "IN", "industry": "Finance"},
    "region": "centralindia",
    "org_admin_email": "Admin@ABC.example",
    "org_admin_name": "Asha Rao",
}  # fmt: skip


def denied_handler(app: FastAPI) -> None:
    @app.exception_handler(PermissionDenied)
    async def _denied(_: Any, e: PermissionDenied) -> JSONResponse:
        return JSONResponse({"error": "FORBIDDEN"}, status_code=403)


class Client:
    """A client company's install: platform endpoints only, with its own Core."""

    def __init__(self, token: str | None, version: str | None = None) -> None:
        self.h = CaptainCoreHarness()
        self.org = InMemoryOrganizationStore()
        self.invites = InviteService(InMemoryStateStore(ttl_s=3600), sso_enabled=lambda: False)
        self.app = FastAPI()
        env = {"CAPTAIN_PLATFORM_TOKEN": token} if token else {}
        if version:
            env["CAPTAIN_VERSION"] = version  # Helm sets it from the image tag (ADR-013)
        install_platform_routes(self.app, self.h.built, InMemoryAdminQueries(self.h.built.infra),
                                self.org, self.invites, env)  # fmt: skip
        self.http = TestClient(self.app)


def stixis(
    install: Client | None, roles: frozenset[str] = frozenset({"platform-admin"})
) -> tuple[CaptainCoreHarness, TestClient]:  # noqa: E501
    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    install_controlplane_routes(app, h.built, lambda: AdminActor("ops@stixis.example", roles),
                                InMemoryCompanyStore(), secrets,
                                install.http if install else None)  # fmt: skip
    return h, TestClient(app)


def token_from_files(c: TestClient, code: str = "abc") -> tuple[str, dict[str, str]]:
    r = c.get(f"/admin/v1/companies/{code}/install-files")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    files = {n: z.read(n).decode() for n in z.namelist()}
    return files["platform-token.txt"].strip(), files


def test_install_files_carry_the_code_region_and_a_platform_token() -> None:
    _, cp = stixis(None)
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 200
    token, files = token_from_files(cp)
    assert 'client          = "abc"' in files["client.tfvars"]
    assert 'location        = "centralindia"' in files["client.tfvars"]
    assert 'key                  = "abc-pilot.tfstate"' in files["client.backend.hcl"]
    assert "CAPTAIN_PLATFORM_TOKEN: captain-platform-token" in files["helm-values-extra.yaml"]
    assert "DELETE platform-token.txt" in files["README.txt"]
    assert len(token) >= 40
    again, _ = token_from_files(cp)
    assert again == token  # the same token every time: it is stored, not regenerated


def test_full_flow() -> None:
    """Create -> install files -> install address -> bootstrap -> invite works -> health."""
    holder: dict[str, Client] = {}

    class Late:  # the install exists only after its token is known
        def request(self, *a: Any, **kw: Any) -> Any:
            return holder["c"].http.request(*a, **kw)

    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    install_controlplane_routes(app, h.built, lambda: AdminActor("ops@stixis.example",
                                frozenset({"platform-admin"})), InMemoryCompanyStore(), secrets,
                                Late())  # type: ignore[arg-type]  # fmt: skip
    cp = TestClient(app)
    created = cp.post("/admin/v1/companies", json=NEW).json()
    assert created["status"] == "onboarding" and created["org_admin_email"] == "admin@abc.example"
    token, _ = token_from_files(cp)
    holder["c"] = install = Client(token)
    install.org.put(Organization(adopters=["browser"]), "asha")  # the company's own choice

    assert cp.post("/admin/v1/companies/abc/bootstrap").status_code == 409  # no address yet
    assert (
        cp.put("/admin/v1/companies/abc/install", json={"admin_url": INSTALL + "/"}).status_code
        == 200
    )
    boot = cp.post("/admin/v1/companies/abc/bootstrap")
    assert boot.status_code == 200, boot.text
    url = boot.json()["invite_url"]
    assert url.startswith(INSTALL + "/accept-invite#token=")

    org, _, _ = install.org.get()
    assert org.company_name == "ABC Pvt Ltd" and org.adopters == ["browser"]  # kept
    admin = install.h.built.infra.identity_store.get_principal("admin@abc.example")
    assert admin is not None and "org-admin" in admin.roles and admin.display_name == "Asha Rao"
    actor, _, _ = install.invites.redeem(url.split("token=", 1)[1])
    assert actor.id == "admin@abc.example"

    view = cp.post("/admin/v1/companies/abc/refresh").json()
    assert view["last_error"] is None
    s = view["last_summary"]
    assert s["company_name"] == "ABC Pvt Ltd" and s["org_admins"] == 1 and s["users"] == 1
    allowed = {"company_name", "adopters", "checklist_done", "users", "org_admins",
               "active_keys", "calls_last_7_days", "profile_updated_at", "checked_at",
               "version"}  # fmt: skip
    assert set(s) <= allowed  # counts and settings only, never evidence

    # The token never appears in the company list, the Stixis ledger or the client ledger.
    listed = cp.get("/admin/v1/companies").text
    assert token not in listed and "token_secret_id" not in listed
    for harness in (h, install.h):
        store = harness.built.infra.ledger_store
        assert isinstance(store, InMemoryLedgerStore)
        text = json.dumps([b for (_p, _t, b) in store.outbox.values()])
        assert token not in text
    stixis_text = json.dumps([b for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()])  # type: ignore[attr-defined]
    assert "company.changed" in stixis_text


def test_wrong_or_missing_platform_token() -> None:
    install = Client("the-real-token-0123456789")
    h, cp = stixis(install)
    cp.post("/admin/v1/companies", json=NEW)
    cp.put("/admin/v1/companies/abc/install", json={"admin_url": INSTALL})
    view = cp.post("/admin/v1/companies/abc/refresh").json()
    assert "did not accept the platform token" in view["last_error"]
    assert cp.post("/admin/v1/companies/abc/bootstrap").status_code == 502
    # Directly: no token configured -> the endpoints do not exist; wrong token -> 401.
    assert Client(None).http.get("/admin/v1/platform/summary").status_code == 404
    bad = install.http.get("/admin/v1/platform/summary", headers={"X-Captain-Platform-Token": "x"})
    assert bad.status_code == 401


def test_only_platform_admins_manage_companies() -> None:
    assert Permission.COMPANIES_WRITE not in ROLE_PERMISSIONS["org-admin"]
    assert Permission.COMPANIES_WRITE not in ROLE_PERMISSIONS["admin"]
    _, cp = stixis(None, frozenset({"org-admin"}))
    assert cp.get("/admin/v1/companies").status_code == 403
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 403


@pytest.mark.parametrize("url", ["http://evil.example", "ftp://x", "javascript:alert(1)"])
def test_install_address_must_be_https(url: str) -> None:
    _, cp = stixis(None)
    cp.post("/admin/v1/companies", json=NEW)
    assert cp.put("/admin/v1/companies/abc/install", json={"admin_url": url}).status_code == 400


def test_codes_are_unique_and_shaped_like_opentofu_client_codes() -> None:
    _, cp = stixis(None)
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 200
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 409
    assert cp.post("/admin/v1/companies", json={**NEW, "code": "ABC Ltd"}).status_code == 422


def test_a_company_added_without_a_code_gets_a_free_one_from_its_name() -> None:
    _, cp = stixis(None)
    body = {"details": {"company_name": "3M Indústria & Co"}, "org_admin_email": "a@b.example"}
    first = cp.post("/admin/v1/companies", json=body).json()
    assert first["code"] == "mindustriaco"
    assert (first["region"], first["environment"]) == ("westeurope", "pilot")
    # Taken, also once deleted: the next one gets a number, within 12 characters.
    cp.post("/admin/v1/companies/mindustriaco/delete",
            json={"confirm_name": "3M Indústria & Co"})  # fmt: skip
    assert cp.post("/admin/v1/companies", json=body).json()["code"] == "mindustriac2"
    for name, code in (("Admin", "admin2"), ("株式会社", "company")):
        r = cp.post("/admin/v1/companies", json={**body, "details": {"company_name": name}})
        assert r.json()["code"] == code


def test_an_email_in_the_domain_field_is_refused_when_the_company_is_added() -> None:
    """Regression (live, 2026-11-26): 'admin@ibm.com' was accepted as a domain, and the
    install refused the bootstrap later with a bare 422."""
    _, cp = stixis(None)
    bad = {**NEW, "details": {**NEW["details"], "domains": ["admin@ibm.com"]}}
    r = cp.post("/admin/v1/companies", json=bad)
    assert r.status_code == 422 and "not a domain name" in r.text
    ok = {**NEW, "details": {**NEW["details"], "domains": ["IBM.com"]}}
    assert cp.post("/admin/v1/companies", json=ok).json()["details"]["domains"] == ["ibm.com"]


def test_an_install_refusal_shows_the_installs_reason() -> None:
    holder: dict[str, Client] = {}

    class Late:
        def request(self, *a: Any, **kw: Any) -> Any:
            return holder["c"].http.request(*a, **kw)

    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    store = InMemoryCompanyStore()
    ops = AdminActor("ops", frozenset({"platform-admin"}))
    install_controlplane_routes(app, h.built, lambda: ops, store, secrets, Late())  # type: ignore[arg-type]
    cp = TestClient(app)
    cp.post("/admin/v1/companies", json=NEW)
    token, _ = token_from_files(cp)
    holder["c"] = Client(token)
    cp.put("/admin/v1/companies/abc/install", json={"admin_url": INSTALL})
    doc = store.get("abc")
    assert doc is not None
    doc["org_admin_email"] = "not-an-email"  # an old record saved before validation
    store.put(doc)
    r = cp.post("/admin/v1/companies/abc/bootstrap")
    assert r.status_code == 502 and "The install answered 400: a valid email address" in r.text


def test_platform_admin_holds_only_what_the_stixis_console_needs() -> None:
    """Companies, Stixis staff (users) and the audit trail; nothing that governs a
    company's own AI use."""
    assert ROLE_PERMISSIONS["platform-admin"] == {
        Permission.COMPANIES_WRITE, Permission.COMPANIES_READ, Permission.USERS_WRITE,
        Permission.KEYS_READ, Permission.AUDIT_READ,
    }  # fmt: skip
    for p in (Permission.BUDGET_WRITE, Permission.AIKEYS_WRITE, Permission.REGISTER_WRITE,
              Permission.KILL_SWITCH, Permission.USAGE_READ, Permission.CONTENT_READ):  # fmt: skip
        assert p not in ROLE_PERMISSIONS["platform-admin"]


def test_visitor_only_looks() -> None:
    """The visitor sees the companies, the staff list and the audit trail, and changes
    nothing: no company, no release, no person."""
    assert ROLE_PERMISSIONS["visitor"] == {
        Permission.COMPANIES_READ, Permission.KEYS_READ, Permission.AUDIT_READ,
    }  # fmt: skip
    assert Permission.COMPANIES_READ not in ROLE_PERMISSIONS["org-admin"]  # Stixis only
    _, admin = stixis(None)
    assert admin.post("/admin/v1/companies", json=NEW).status_code == 200
    _, visitor = stixis(None, frozenset({"visitor"}))
    assert visitor.post("/admin/v1/companies", json=NEW).status_code == 403
    assert visitor.put("/admin/v1/companies/abc", json={"status": "active"}).status_code == 403
    gone = visitor.post("/admin/v1/companies/abc/delete", json={"confirm_name": "x"})
    assert gone.status_code == 403
    assert visitor.put("/admin/v1/releases/stable", json={"version": "1.2.3"}).status_code == 403
    assert visitor.get("/admin/v1/companies/abc/install-files").status_code == 403  # has a token


def test_visitor_can_read_companies_dashboard_and_releases() -> None:
    install = Client("tok-0123456789abcdef0123456789")
    _, visitor = stixis(install, frozenset({"visitor"}))
    assert visitor.get("/admin/v1/companies").status_code == 200
    assert visitor.get("/admin/v1/companies/dashboard").status_code == 200
    assert visitor.get("/admin/v1/releases").status_code == 200


def test_dashboard_counts_companies_and_flags_what_needs_attention() -> None:
    install = Client("tok-0123456789abcdef0123456789")
    _, cp = stixis(install)
    assert cp.get("/admin/v1/companies/dashboard").json()["companies"] == 0
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies", json={**NEW, "code": "xyz"})
    cp.put("/admin/v1/companies/abc/install", json={"admin_url": INSTALL})
    d = cp.get("/admin/v1/companies/dashboard").json()
    assert d["companies"] == 2 and d["status"]["onboarding"] == 2
    assert d["pipeline"] == {"added": 2, "address_set": 1, "bootstrapped": 0, "healthy": 0}
    assert d["health"]["not_installed"] == 1 and d["health"]["not_checked"] == 1
    reasons = {a["code"]: a["reason"] for a in d["needs_attention"]}
    assert "not connected" in reasons["xyz"] and "Refresh status" in reasons["abc"]
    _, other = stixis(None, frozenset({"org-admin"}))
    assert other.get("/admin/v1/companies/dashboard").status_code == 403


def test_plain_http_install_addresses_only_for_named_qa_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, cp = stixis(None)
    cp.post("/admin/v1/companies", json=NEW)
    url = "http://captain-abc-admin:8100"
    assert cp.put("/admin/v1/companies/abc/install", json={"admin_url": url}).status_code == 400
    monkeypatch.setenv("CAPTAIN_INSECURE_INSTALL_HOSTS", "captain-abc-admin")
    assert cp.put("/admin/v1/companies/abc/install", json={"admin_url": url}).status_code == 200
    other = {"admin_url": "http://elsewhere:8100"}
    assert cp.put("/admin/v1/companies/abc/install", json=other).status_code == 400


def test_delete_needs_the_typed_name_and_hides_the_company_without_destroying_it() -> None:
    h, cp = stixis(None)
    cp.post("/admin/v1/companies", json=NEW)
    url = "/admin/v1/companies/abc/delete"
    for wrong in ("", "abc", "abc pvt ltd"):
        r = cp.post(url, json={"confirm_name": wrong})
        assert r.status_code == 400 and r.json()["detail"]["error"] == "NAME_MISMATCH"
    assert len(cp.get("/admin/v1/companies").json()) == 1

    assert cp.post(url, json={"confirm_name": "ABC Pvt Ltd"}).json() == {"status": "deleted"}
    assert cp.get("/admin/v1/companies").json() == []
    assert cp.get("/admin/v1/companies/dashboard").json()["companies"] == 0
    # Nothing can act on it any more.
    assert cp.get("/admin/v1/companies/abc").status_code == 404
    assert cp.put("/admin/v1/companies/abc", json={"status": "active"}).status_code == 404
    assert cp.get("/admin/v1/companies/abc/install-files").status_code == 404
    assert cp.post("/admin/v1/companies/abc/bootstrap").status_code == 404
    assert cp.post(url, json={"confirm_name": "ABC Pvt Ltd"}).status_code == 404
    # The code is never reused: a new company must not open the old one's data.
    again = cp.post("/admin/v1/companies", json=NEW)
    assert again.status_code == 409 and "deleted company" in again.text
    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    ledger = json.dumps([b for (_p, _t, b) in store.outbox.values()])
    assert '"action": "deleted"' in ledger and "ops@stixis.example" in ledger


def test_only_platform_admins_delete_companies() -> None:
    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    store = InMemoryCompanyStore()
    roles = {"now": frozenset({"platform-admin"})}
    install_controlplane_routes(app, h.built, lambda: AdminActor("u", roles["now"]), store, secrets)
    cp = TestClient(app)
    cp.post("/admin/v1/companies", json=NEW)
    for role in ("org-admin", "admin", "auditor"):
        roles["now"] = frozenset({role})
        r = cp.post("/admin/v1/companies/abc/delete", json={"confirm_name": "ABC Pvt Ltd"})
        assert r.status_code == 403, role
    doc = store.get("abc")
    assert doc is not None and doc["status"] == "onboarding"


def shared(
    destroy: Any,
) -> tuple[CaptainCoreHarness, InMemoryCompanyStore, dict[str, Any], TestClient]:
    """A shared Captain's console, with storage faked."""
    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    store = InMemoryCompanyStore()
    roles = {"now": frozenset({"platform-admin"})}
    install_controlplane_routes(
        app, h.built, lambda: AdminActor("ops", roles["now"]), store, secrets,
        provision=lambda code: f"https://{code}.stixis.test", destroy=destroy,
    )  # fmt: skip
    return h, store, roles, TestClient(app)


def long_ago(store: InMemoryCompanyStore) -> None:
    doc = store.get("abc")
    assert doc is not None
    store.put({**doc, "deleted_at": "2026-01-01T00:00:00+00:00"})


def test_destroy_is_a_second_step_on_a_deleted_company() -> None:
    done: list[str] = []

    def destroy(code: str) -> dict[str, Any]:
        done.append(code)
        return {"archive": "abc-1.zip", "archive_sha256": "0" * 64, "evidence_records": 7}

    h, store, roles, cp = shared(destroy)
    cp.post("/admin/v1/companies", json=NEW)
    url, name = "/admin/v1/companies/abc/destroy", {"confirm_name": "ABC Pvt Ltd"}

    assert cp.post(url, json=name).json()["detail"]["error"] == "NOT_DELETED"
    cp.post("/admin/v1/companies/abc/delete", json=name)
    assert cp.post(url, json=name).json()["detail"]["error"] == "TOO_SOON"
    long_ago(store)

    roles["now"] = frozenset({"org-admin"})
    assert cp.post(url, json=name).status_code == 403
    assert cp.get("/admin/v1/companies?deleted=true").status_code == 403
    roles["now"] = frozenset({"platform-admin"})
    assert cp.post(url, json={"confirm_name": "abc"}).status_code == 400
    assert done == []

    r = cp.post(url, json=name)
    assert r.status_code == 200, r.text
    assert done == ["abc"] and r.json()["archive"] == "abc-1.zip"
    left = store.get("abc")
    assert left is not None and "org_admin_email" not in left and "token_secret_id" not in left
    assert [c["code"] for c in cp.get("/admin/v1/companies?deleted=true").json()] == ["abc"]
    assert cp.post(url, json=name).json()["detail"]["error"] == "DESTROYED"
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 409  # code stays taken
    ledger = json.dumps([b for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()])  # type: ignore[attr-defined]
    assert "destroyed the data of" in ledger and "abc-1.zip" in ledger


def test_a_failed_destroy_can_be_retried() -> None:
    def broken(code: str) -> dict[str, Any]:
        raise OSError("disk full")

    _h, store, _roles, cp = shared(broken)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies/abc/delete", json={"confirm_name": "ABC Pvt Ltd"})
    long_ago(store)
    r = cp.post("/admin/v1/companies/abc/destroy", json={"confirm_name": "ABC Pvt Ltd"})
    assert r.status_code == 502 and "disk full" in r.text
    after = store.get("abc")
    assert after is not None and not after.get("destroyed_at") and after["token_secret_id"]


def test_a_dedicated_installs_data_cannot_be_destroyed_from_here() -> None:
    _, cp = stixis(None)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies/abc/delete", json={"confirm_name": "ABC Pvt Ltd"})
    r = cp.post("/admin/v1/companies/abc/destroy", json={"confirm_name": "ABC Pvt Ltd"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "NOT_SHARED"


def test_a_shared_captain_wires_destroy_from_its_tenancy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server passes only `provision`; destroy comes from the running shared Captain."""
    done: list[str] = []

    class Running:
        def destroy(self, code: str) -> dict[str, Any]:
            done.append(code)
            return {"archive": "abc-1.zip", "archive_sha256": "0" * 64, "evidence_records": 0}

    monkeypatch.setattr("captain.tenancy._ACTIVE", {"tenancy": Running()})
    _h, store, _roles, cp = shared(None)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies/abc/delete", json={"confirm_name": "ABC Pvt Ltd"})
    long_ago(store)
    r = cp.post("/admin/v1/companies/abc/destroy", json={"confirm_name": "ABC Pvt Ltd"})
    assert r.status_code == 200, r.text
    assert done == ["abc"]


RESTORE = "/admin/v1/companies/abc/restore"
NAMED = {"confirm_name": "ABC Pvt Ltd"}


def test_a_deleted_company_can_be_restored_suspended() -> None:
    h, store, roles, cp = shared(None)
    cp.post("/admin/v1/companies", json=NEW)
    assert cp.post(RESTORE).json()["detail"]["error"] == "NOT_DELETED"
    cp.post("/admin/v1/companies/abc/delete", json=NAMED)

    roles["now"] = frozenset({"org-admin"})
    assert cp.post(RESTORE).status_code == 403
    roles["now"] = frozenset({"platform-admin"})
    r = cp.post(RESTORE)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "suspended" and r.json()["org_admin_email"]
    left = store.get("abc")
    assert left is not None and "deleted_at" not in left and left["token_secret_id"]
    assert [c["code"] for c in cp.get("/admin/v1/companies").json()] == ["abc"]
    assert cp.get("/admin/v1/companies?deleted=true").json() == []
    ledger = json.dumps([b for (_p, _t, b) in h.built.infra.ledger_store.outbox.values()])  # type: ignore[attr-defined]
    assert '"action": "restored"' in ledger


def test_destroyed_data_cannot_be_restored() -> None:
    def destroy(code: str) -> dict[str, Any]:
        return {"archive": "abc-1.zip", "archive_sha256": "0" * 64, "evidence_records": 0}

    _h, store, _roles, cp = shared(destroy)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies/abc/delete", json=NAMED)
    long_ago(store)
    cp.post("/admin/v1/companies/abc/destroy", json=NAMED)
    assert cp.post(RESTORE).json()["detail"]["error"] == "DESTROYED"


@pytest.mark.parametrize(
    ("failure", "restorable"),
    [(NothingRemoved("database busy"), True), (OSError("key file locked"), False)],
)
def test_restore_after_a_failed_destroy_only_if_nothing_was_removed(
    failure: Exception, restorable: bool
) -> None:
    def broken(code: str) -> dict[str, Any]:
        raise failure

    _h, store, _roles, cp = shared(broken)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies/abc/delete", json=NAMED)
    long_ago(store)
    assert cp.post("/admin/v1/companies/abc/destroy", json=NAMED).status_code == 502
    r = cp.post(RESTORE)
    assert r.status_code == (200 if restorable else 409), r.text


# ------------------------------------------------------------------ releases (ADR-013)


def test_release_channels_show_which_installs_need_an_upgrade() -> None:
    """Stixis sets each channel's version; each install reports the version it runs."""
    holder: dict[str, Client] = {}

    class Late:  # the install exists only after its token is known
        def request(self, *a: Any, **kw: Any) -> Any:
            return holder["c"].http.request(*a, **kw)

    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    install_controlplane_routes(app, h.built, lambda: AdminActor("ops@stixis.example",
                                frozenset({"platform-admin"})), InMemoryCompanyStore(), secrets,
                                Late())  # type: ignore[arg-type]  # fmt: skip
    cp = TestClient(app)
    cp.post("/admin/v1/companies", json=NEW)
    cp.post("/admin/v1/companies", json={**NEW, "code": "xyz"})
    token, files = token_from_files(cp)
    assert "image:" not in files["helm-values-extra.yaml"]  # no version set yet
    holder["c"] = Client(token, version="0.9.2")
    cp.put("/admin/v1/companies/abc/install", json={"admin_url": INSTALL})

    def rows() -> dict[str, dict[str, Any]]:
        return {r["code"]: r for r in cp.get("/admin/v1/releases").json()["companies"]}

    rel = cp.get("/admin/v1/releases").json()
    assert [(c["name"], c["version"]) for c in rel["channels"]] == [
        ("stable", None), ("early", None)]  # fmt: skip
    assert rel["shared_version"] is None  # not a shared Captain
    assert rows()["abc"]["state"] == "no_target" and rows()["abc"]["channel"] == "stable"

    # Stixis puts 0.9.3 on the stable channel; abc's install has not been checked since.
    r = cp.put("/admin/v1/releases/stable", json={"version": "0.9.3", "notes": "Fixes"})
    assert r.status_code == 200 and r.json()["updated_by"] == "ops@stixis.example"
    assert cp.put("/admin/v1/releases/beta", json={"version": "1.0"}).status_code == 404
    assert cp.put("/admin/v1/releases/stable", json={"version": "0.9 3"}).status_code == 422
    assert rows()["abc"]["state"] == "not_reported"
    assert cp.post("/admin/v1/companies/abc/refresh").json()["last_summary"]["version"] == "0.9.2"
    abc = rows()["abc"]
    assert (abc["running"], abc["target"], abc["state"]) == ("0.9.2", "0.9.3", "upgrade_due")
    assert rows()["xyz"]["state"] == "not_reported"  # never installed
    counts = cp.get("/admin/v1/releases").json()["counts"]
    assert counts == {"up_to_date": 0, "upgrade_due": 1, "not_reported": 1, "no_target": 0,
                      "shared": 0}  # fmt: skip
    dash = cp.get("/admin/v1/companies/dashboard").json()
    assert dash["releases"]["upgrade_due"] == 1
    assert any(a["reason"] == "Runs version 0.9.2; should run 0.9.3"
               for a in dash["needs_attention"])  # fmt: skip
    _, files = token_from_files(cp)
    assert 'tag: "0.9.3"' in files["helm-values-extra.yaml"]
    assert "--set image.tag=<version>" in files["README.txt"]

    # Pinned while the client tests: the pin is the target, not the channel.
    url = "/admin/v1/companies/abc/release"
    r = cp.put(url, json={"channel": "early", "pinned_version": "0.9.2"})
    assert r.status_code == 200, r.text
    assert (r.json()["target"], r.json()["state"]) == ("0.9.2", "up_to_date")
    assert cp.put(url, json={"channel": "nightly"}).status_code == 422
    assert cp.put(url, json={"channel": "early"}).json()["state"] == "no_target"  # pin removed
    cp.put("/admin/v1/releases/early", json={"version": "0.9.2"})
    assert rows()["abc"]["state"] == "up_to_date"

    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    ledger = json.dumps([b for (_p, _t, b) in store.outbox.values()])
    for action in ("set the release channel to early for", "pinned version 0.9.2 for",
                   "removed the version pin of", '"version": "0.9.3"'):  # fmt: skip
        assert action in ledger, action
    from captain.api.describe import describe

    said = describe({"event_type": "company.changed", "principal_id": "ops@stixis.example",
                     "details": {"channel": "stable", "version": "0.9.3"}})  # fmt: skip
    assert "set the stable release channel to version 0.9.3." in said["headline"]


def test_companies_on_a_shared_captain_run_its_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPTAIN_VERSION", "1.4.0")
    h = CaptainCoreHarness()
    app = FastAPI()
    denied_handler(app)
    secrets = SecretsService(InMemorySecretStore(), LocalKeyWrapper(bytes(range(32))))
    install_controlplane_routes(
        app, h.built, lambda: AdminActor("ops@stixis.example", frozenset({"platform-admin"})),
        InMemoryCompanyStore(), secrets, provision=lambda code: f"https://{code}.stixis.test",
    )  # fmt: skip
    cp = TestClient(app)
    assert cp.post("/admin/v1/companies", json=NEW).status_code == 200
    rel = cp.get("/admin/v1/releases").json()
    assert rel["shared_version"] == "1.4.0"
    row = rel["companies"][0]
    assert (row["state"], row["running"], row["target"], row["channel"]) == (
        "shared", "1.4.0", "1.4.0", None)  # fmt: skip
    r = cp.put("/admin/v1/companies/abc/release", json={"channel": "early"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "SHARED"


def test_only_platform_admins_see_or_change_releases() -> None:
    _, other = stixis(None, frozenset({"org-admin"}))
    assert other.get("/admin/v1/releases").status_code == 403
    assert other.put("/admin/v1/releases/stable", json={"version": "1.0"}).status_code == 403
    r = other.put("/admin/v1/companies/abc/release", json={"channel": "early"})
    assert r.status_code == 403


def test_the_running_version_is_the_image_tag() -> None:
    from captain.version import running_version

    assert running_version({"CAPTAIN_VERSION": "0.9.3"}) == "0.9.3"
    assert running_version({"CAPTAIN_VERSION": " 1.2.0-rc.1 "}) == "1.2.0-rc.1"
    assert running_version({"CAPTAIN_VERSION": "bad tag!"}) != "bad tag!"
    assert running_version({}) != ""
