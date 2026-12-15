# Stixis super admin: onboarding a new company

You run Stixis's own Captain, with the control plane switched on (`CAPTAIN_CONTROL_PLANE=1`) and the role **platform-admin**. Each company gets its own separate Captain; the **Companies** page tracks them. No company's AI activity or evidence ever comes to this page.

## 1. Add the company
1. **Companies (Stixis) → Add a company**: company name, email (its domain is saved), country, industry (one or more), and the **org admin** (email and name). Captain makes the company's short code from its name, and uses the pilot environment in `westeurope`.
2. **Expected:** the company shows as **Onboarding** at the top of the list, and its edit panel opens. The list shows the newest company first; each row has view, edit and delete, and an **Active** switch.

## 2. Download the install files
1. In the company's edit panel (pencil icon), press **Download install files**. The zip holds `client.tfvars`, `client.backend.hcl`, `helm-values-extra.yaml`, `platform-token.txt` and a README.
2. Follow `deploy/opentofu/azure/README.md` in the company's subscription (fill in the CHANGE lines, `tofu apply`, `helm install`).
3. Store `platform-token.txt` in the install's Key Vault as the secret `captain-platform-token`, merge `helm-values-extra.yaml` into the Helm values, then **delete `platform-token.txt`**.
4. **Expected:** the company's Captain answers at its admin address, `/admin/v1/health` returns 200.

## 3. Connect and generate the URL
1. In the edit panel, enter the install's admin address (https) under **Company captain URL**, **Save address**.
2. Press **Generate URL**. **Expected:** a one-time sign-in link for the org admin. Copy it and send it to them securely. It works once, for 7 days, and is not kept here (press Generate URL again for a new one).
   - If the company has already connected SSO, there is no link: the org admin signs in with SSO.
3. Open the company with the view (eye) icon and press **Refresh status**. **Expected:** "1 users (1 org admins) · 0 Captain keys · ...", no problem shown.

## 4. Hand over
- Point the org admin to the onboarding guide (`org-admin-onboarding`, also on their dashboard).
- When they are live, switch it to **Active**. **Inactive** marks a company that has stopped (it does not switch their Captain off).

## 5. Releases
The **Releases** page shows which Captain version each company's install should run, and which it runs (from its last **Refresh status**).
1. **Set a channel's version:** **Set version** next to **Stable** or **Early**, enter the image tag (for example `0.9.3`), **Save**. **Expected:** installs on that channel that run another version show **Upgrade due**, and appear under **Needs attention** on the dashboard.
2. **Try a version first:** move one or two installs to **Early** with **Change**, set Early's version, and set Stable's once those run well.
3. **Hold an install on one version:** **Change**, enter it under **Pin to version**, **Save**. Clear the field to follow the channel again.
4. **Upgrade:** nothing is pushed. Send whoever runs the install the command shown under **Change**, then press **Refresh status** for it on **Companies**. **Expected:** **Up to date**.

Companies on a shared Captain run its version and are upgraded with it.

## If something goes wrong
| You see | Likely cause | Fix |
|---|---|---|
| "did not accept the platform token" | Token not in the install's Key Vault / Helm values, or a different one | Redo step 2.3 with the token from this company's install files |
| "could not be reached" | Wrong address, network, or the install is down | Open `<address>/admin/v1/health` from a Stixis network |
| Generate URL says invites are not configured | The install's Admin API has no invite store | Use the current Helm chart and image |
| Releases shows **Not reported** after a check | The install runs a version from before release channels | Upgrade it once with the current chart; later checks report its version |
