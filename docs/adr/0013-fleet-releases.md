# ADR-013: Release channels and version pinning for client installs

- Status: Accepted 2026-12-10. Built and tested with unit tests and a Helm render; not yet tried in a browser or against a real client install.
- Related: ADR-007 (product model), ADR-008 (shared Captain)
- Source: `IMPLEMENTATION_PLAN.md` §1 and §7 ("fleet ops: version pinning, release channels, content-free health monitoring").

## Requirement
Stixis runs many client installs. It needs to know which Captain version each one runs, say which version each should run, try a new version on a few installs before the rest, and keep one install on a known version while its client tests an upgrade. Health checks already exist and carry counts only.

## Decision
1. **Each install reports its version.**
   - Helm passes the image tag to every Captain service as `CAPTAIN_VERSION`. Without it (local runs, Compose), the Python package version is used.
   - The platform summary that the Stixis console fetches with **Check now** now includes `version`. It is still counts and settings only.
2. **Two channels: stable and early.**
   - On the Stixis console's **Releases** page, a platform admin sets the version for each channel, with optional notes.
   - A new install follows **stable**.
   - **Early** is for installs that take a version first, for example Stixis's own or a willing client's.
3. **A dedicated install follows one channel, or is pinned.**
   - A pin keeps the install on one version whatever its channel says. Clearing the pin returns it to its channel.
   - The version an install should run is its pin if it has one, otherwise its channel's version.
4. **Status per install.**
   - **Up to date:** it runs the version it should run.
   - **Upgrade due:** it runs a different version. These also appear under **Needs attention** on the Stixis dashboard.
   - **Not reported:** it has not been checked since, or it is older than this change.
   - **No version set:** its channel has no version yet.
5. **Nothing is pushed.** Each company keeps its own isolated install (ADR-007), and the control plane never changes a client's software. Whoever runs the install upgrades it:

   ```
   helm upgrade captain <chart> -n captain --reuse-values --set image.tag=<version>
   ```

   The install files now carry the version the install should run (`image.tag` in `helm-values-extra.yaml`) once its channel has one.
6. **Shared Captain.** Companies on a shared Captain (ADR-008) run the shared deployment's version and are upgraded with it. Channels and pins do not apply to them, and changing one is refused (`409 SHARED`).
7. **Recorded.** Setting a channel's version, moving an install to another channel, and pinning or unpinning are written to the Stixis ledger as company changes, with their own wording on the Audit page.

## Consequences
- The version shown as running is the one from the install's last health check. Press **Check now** after an upgrade, or wait for the next check.
- Versions are compared as text. Any difference is "Upgrade due", including an install that runs a newer version than its channel (for example one moved from early back to stable). That install should be moved back to the version it should run, or pinned.
- New storage: table `cp_release_channels` (migration 0016). It is empty on every install except Stixis's.

## Not done
- **Automatic upgrades,** for example a job inside each install that pulls its channel's version. That needs a decision on who may change a client's software, and when.
- **Maintenance windows** and an upgrade history per install.
