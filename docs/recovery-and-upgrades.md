# Recovery targets, upgrades and patching

Written 2026-12-16 from the repository. It answers CTO review F12 (recovery targets) and the
v0.9 operability requirement (upgrade, rollback, monthly patch cycle).

**Read this first.** The numbers below are **proposed targets**. Nobody has agreed them and none
has been measured: the restore drill has been run on a development database only, not on a
real cloud install. A target becomes a promise only after the CTO confirms it and a drill on the
real install meets it. The procedures are written from how the repository works today; where
something is not automated, the text says so.

## 1. Recovery targets (proposed)

RPO = how much recent data may be lost. RTO = how long until Captain works again.

| What | RPO (proposed) | RTO (proposed) | How it is met |
|---|---|---|---|
| PostgreSQL: keys, budgets, settings, ledger rows | 15 minutes | 4 hours | Managed point-in-time restore, then `alembic upgrade head`, worker, ledger verify (runbook section 7) |
| Provable evidence (anchored ledger) | 1 hour | 4 hours | The worker anchors a signed Merkle root to write-once storage every hour. Anything up to the last anchor can be proven intact after a restore |
| Gateway, Core, MCP (no stored state) | not applicable | 15 minutes | Redeploy or roll back with Helm. Two replicas and readiness probes keep them serving through a single pod loss |
| Admin API and console | not applicable | 4 hours | One replica; redeploy |
| Worker (ledger writer) | not applicable | 1 hour | One replica by design. While it is down, decisions wait in the outbox and are sealed when it returns (runbook section 5) |

How to read the proposed numbers:
- **15 minutes for PostgreSQL** is only valid if your cloud's point-in-time restore is that fine.
  Check your provider's documented granularity. If it is coarser, raise the number; do not quote
  15 minutes to a client.
- **Evidence lost after a restore:** rows written after the restore point are gone from the database.
  The hourly anchors are the reference for what had been sealed (runbook section 7).
- **Region loss is not covered.** Geo-redundant backups are switched off on purpose (ADR-005): a
  second copy would outlive an erasure. If a client needs region-level recovery, that is a design
  decision to make with them, together with the erasure promise.
- **Backups are kept 7 to 30 days** (`backup_retention_days`, capped at 30 for the erasure promise).
  A recovery point older than that does not exist.

## 2. Prove the targets: restore drill

Run it on a schedule (proposed: every quarter, and before every client go-live):

```
python scripts/restore_drill.py --scratch-url postgresql+psycopg://USER:PASS@HOST/captain_restore_test
```

It restores a backup into an empty scratch database and verifies the ledger there (read-only against
the source; see the script header). Record every run:

| Date | Who | Backup age (RPO seen) | Time to restored and verified (RTO seen) | Ledger verify | Notes |
|---|---|---|---|---|---|
| | | | | | |

A run that is slower or older than the targets above means the target, or the setup, must change.

## 3. Upgrading an install

An upgrade changes the Captain version of one install. Nothing is pushed to a client's install
(ADR-013): whoever runs the install does this.

Before:
1. Note the running version (Releases page, or `CAPTAIN_VERSION`). That is the rollback target.
2. Take a database backup, or confirm the last automatic one is recent.
3. Read the release notes for any migration that cannot be undone (for example migration `0020`,
   runbook section 10, "Database rollback").
4. Run the tests and the policy tests for the release (`pytest`, `opa test policies/`).

Upgrade:
1. **Migrate the database first.** The Helm chart does not run migrations. On a dedicated install run
   `alembic upgrade head` against its database. On the shared QA install the `init` container runs
   `python -m captain.tenancy migrate-all`, which migrates Stixis's schema and every company's.
2. **Roll the services:** `helm upgrade captain <chart> -n captain --reuse-values --set image.tag=<version>`.
   - Gateway, Core and MCP have two replicas and readiness probes, so Kubernetes' rolling update
     keeps them serving.
   - Admin has one replica: a short gap in the console is expected.
   - The worker is replaced with `Recreate`, never two at once. Decisions wait in the outbox for the
     few seconds it is down.
3. **Check:** `/health` on each service, the Releases page ("Check now"), then **Verify ledger**, then
   one test call through the gateway.

**Blue-green.** The v0.9 plan mentions a blue-green rollout of the gateway. That is **not
automated** here. The chart does a rolling update. If a client wants blue-green, install a second
release with the new image tag beside the old one, test it, then move traffic. This is safe only if
every migration keeps the previous version working: do not drop or rename a column in the same
release that stops using it (add first, remove one release later). That is the rule for new
migrations; older ones have not been audited against it.

Rollback:
1. Set the image tag back: `helm rollback captain` or `helm upgrade ... --set image.tag=<old>`.
2. **Do not downgrade the database** unless the release notes say it is safe. Some downgrades delete
   data (migration `0020` removes key registrations). If the old version cannot run on the new
   schema, restore the backup from step 2 instead and accept the RPO above.

## 4. Monthly patch cycle (proposed)

| When | What |
|---|---|
| Week 1 | Read the CI scan results (dependency, image, secrets; see `.github/workflows/ci.yml`). Update the exact pins in `backend/pyproject.toml` and the `package-lock.json` files. Rebuild the images to pick up operating-system patches. Re-run `python scripts/licence_register.py` and commit `docs/licences.md` |
| Week 2 | Run the full tests. Release to Stixis's own install and the **early** channel (ADR-013) |
| Week 3 | If nothing broke, move the **stable** channel to the new version. Clients upgrade when they choose |
| Week 4 | Record what changed and who approved it in the change log |

Out-of-cycle fixes (proposed): a critical vulnerability in something Captain runs is patched within
72 hours of the fix being available; a high one within 14 days. These are proposals for the CTO to
set.

Every dependency is pinned to an exact version. An upgrade is a reviewed change: read the changelog,
run the tests, then merge. Do not use floating versions.

## 5. What is not done

- None of the targets here is measured. No drill has run on a real cloud install.
- No automatic upgrade, no maintenance windows, no upgrade history per install (ADR-013 lists these
  as later work).
- Blue-green and region-level recovery are options, not features.
