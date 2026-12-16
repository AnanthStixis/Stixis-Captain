import {
  ActionIcon,
  Alert,
  Box,
  Button,
  Code,
  Group,
  List,
  MultiSelect,
  PasswordInput,
  Select,
  SimpleGrid,
  Stack,
  Text,
  Textarea,
  TextInput,
} from "@mantine/core";
import { CopyButton } from "../components/CopyButton";
import { IconCheck, IconCopy, IconLogin, IconPlugConnected, IconPlus, IconPower, IconTrash } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { api } from "../api";
import { roleText } from "../App";
import { notifyError, notifyOk } from "../components/common";
import { StatusBadge } from "../components/ui";
import { C } from "../theme";
import { ROLES } from "./Users";

/** A numbered step heading ("1  Register Captain in your provider"). */
function StepTitle({ n, children }: { n: number; children: ReactNode }) {
  return (
    <Group gap={10} wrap="nowrap" mt={4}>
      <Box
        aria-hidden
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          flex: "none",
          width: 22,
          height: 22,
          borderRadius: "50%",
          background: C.accentSoft,
          color: C.accentHover,
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        {n}
      </Box>
      <Text size="sm" fw={600} c={C.heading}>
        {children}
      </Text>
    </Group>
  );
}

interface SsoPublic {
  provider: string;
  issuer: string;
  client_id: string;
  secret_last4: string;
  roles_claim: string;
  group_roles: Record<string, string[]>;
  idp_sso_url?: string;
  groups_attribute?: string;
  tested_by: string | null;
  tested_at: string | null;
  turned_on_by: string | null;
}
interface SsoView {
  on: boolean;
  managed_by_install: boolean;
  redirect_uri: string | null;
  acs_url?: string | null;
  can_edit: boolean;
  active: SsoPublic | null;
  draft: SsoPublic | null;
}

type Provider = "entra" | "okta" | "google" | "oidc" | "saml";
const PROVIDERS: { value: Provider; label: string }[] = [
  { value: "entra", label: "Microsoft Entra ID" },
  { value: "okta", label: "Okta" },
  { value: "google", label: "Google" },
  { value: "oidc", label: "Other (OpenID Connect)" },
  { value: "saml", label: "SAML 2.0 (not yet tried with a real provider)" },
];

const TEST_RESULTS: Record<string, { ok: boolean; text: string }> = {
  ok: { ok: true, text: "Test sign-in worked. You can now turn SSO on." },
  not_admin: {
    ok: false,
    text: "The test sign-in worked, but that account would not be an org admin. Sign in with your own account (the same email as here), or map your admin group to Org admin.",
  },
  no_role: {
    ok: false,
    text: "The provider signed you in, but none of your groups gives a Captain role and your email is not a Captain user.",
  },
  denied: {
    ok: false,
    text: "The provider refused the sign-in (check the redirect address and that you are assigned to the app).",
  },
  state: {
    ok: false,
    text: "The test took too long or was started twice. Try again.",
  },
  unreachable: {
    ok: false,
    text: "Captain could not reach the provider. Check the tenant, domain or address.",
  },
  failed: {
    ok: false,
    text: "The provider's answer could not be verified. Check the client ID and secret.",
  },
  forbidden: { ok: false, text: "Only an org admin can test sign-in." },
  no_settings: { ok: false, text: "Save the settings first." },
};

/** issuer from the friendly field per provider */
function issuerOf(p: Provider, v: string): string {
  const x = v.trim().replace(/\/+$/, "");
  if (p === "entra")
    return x.startsWith("https://")
      ? x
      : `https://login.microsoftonline.com/${x}/v2.0`;
  if (p === "okta") return x.startsWith("https://") ? x : `https://${x}`;
  if (p === "google") return "https://accounts.google.com";
  return x;
}
function fieldOf(p: Provider, issuer: string): string {
  const m = issuer.match(
    /^https:\/\/login\.microsoftonline\.com\/([^/]+)\/v2\.0$/,
  );
  if (p === "entra" && m?.[1]) return m[1];
  if (p === "okta") return issuer.replace(/^https:\/\//, "");
  return issuer;
}

export function SsoSetup() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["sso-settings"],
    queryFn: () => api.get<SsoView>("/sso/settings"),
  });
  const [result] = useState(() => {
    const code = new URLSearchParams(window.location.search).get("sso_test");
    if (code) window.history.replaceState({}, "", window.location.pathname);
    return code ? (TEST_RESULTS[code] ?? TEST_RESULTS.failed) : null;
  });
  const v = q.data;
  const cur = v?.draft ?? v?.active ?? null;
  const [provider, setProvider] = useState<Provider>("entra");
  const [where, setWhere] = useState("");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [ssoUrl, setSsoUrl] = useState("");
  const [cert, setCert] = useState("");
  const [groupsAttr, setGroupsAttr] = useState("groups");
  const [groups, setGroups] = useState<{ group: string; roles: string[] }[]>(
    [],
  );
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => {
    if (!cur) return;
    const p = (cur.provider as Provider) || "oidc";
    setProvider(p);
    setWhere(fieldOf(p, cur.issuer));
    setClientId(cur.client_id);
    setSsoUrl(cur.idp_sso_url ?? "");
    setGroupsAttr(cur.groups_attribute ?? "groups");
    setGroups(
      Object.entries(cur.group_roles).map(([group, roles]) => ({
        group,
        roles,
      })),
    );
  }, [cur?.issuer, cur?.client_id, cur?.provider]); // eslint-disable-line react-hooks/exhaustive-deps

  if (q.isLoading || !v) return null;
  const refresh = () => qc.invalidateQueries({ queryKey: ["sso-settings"] });
  const run = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(what);
    try {
      await fn();
      await refresh();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(null);
    }
  };

  if (v.managed_by_install)
    return (
      <Text size="sm" c="dimmed">
        SSO is set by this install's settings ({v.active?.issuer}). Ask whoever
        runs your Captain to change it.
      </Text>
    );
  if (!v.can_edit)
    return (
      <Alert color="yellow">
        SSO cannot be set up here yet: the install needs its public console
        address and a secret store. Ask whoever runs your Captain (Stixis).
      </Alert>
    );

  const saml = provider === "saml";
  const tested = !!v.draft?.tested_at;
  const whereLabel = {
    entra: "Directory (tenant) ID",
    okta: "Okta domain",
    google: "",
    oidc: "Issuer URL",
    saml: "Provider entity ID (issuer)",
  }[provider];
  const wherePh = {
    entra: "00000000-0000-0000-0000-000000000000",
    okta: "abc.okta.com",
    google: "",
    oidc: "https://login.example.com",
    saml: "https://sts.windows.net/<tenant>/",
  }[provider];
  return (
    <Stack gap="sm">
      {result && (
        <Alert color={result.ok ? "green" : "red"}>{result.text}</Alert>
      )}
      {v.on ? (
        <Group gap="sm">
          <StatusBadge tone="good" icon={IconCheck}>
            SSO is on
          </StatusBadge>
          <Text size="sm" c="dimmed">
            {v.active?.issuer} · turned on by {v.active?.turned_on_by}
          </Text>
        </Group>
      ) : (
        <Text size="sm">
          Connect your identity provider so everyone signs in with their company
          account (and its password and MFA). Until then you are signed in with
          a one-time link.
        </Text>
      )}
      <Stack gap={6}>
        <StepTitle n={1}>Register Captain in your provider</StepTitle>
        <Text size="sm" c="dimmed">
          {saml
            ? "Create a SAML app called \"Captain\" with this reply (ACS) address, send the user's email and groups as attributes, and ask for signed, unencrypted assertions:"
            : "Create a web app called \"Captain\" with this redirect address, and add a groups claim to its tokens:"}
        </Text>
        <Group gap="xs" wrap="nowrap">
          <Code style={{ flex: 1, wordBreak: "break-all" }}>{saml ? v.acs_url : v.redirect_uri}</Code>
          <CopyButton value={(saml ? v.acs_url : v.redirect_uri) ?? ""}>
            {({ copied, copy }) => (
              <Button size="xs" variant="default" leftSection={copied ? <IconCheck size={14} /> : <IconCopy size={14} />} onClick={copy}>
                {copied ? "Copied" : "Copy"}
              </Button>
            )}
          </CopyButton>
        </Group>
      </Stack>
      <StepTitle n={2}>Enter its details</StepTitle>
      <Select
        label="Identity provider"
        data={PROVIDERS}
        value={provider}
        allowDeselect={false}
        maw={360}
        onChange={(p) => {
          setProvider((p ?? "oidc") as Provider);
          setWhere("");
        }}
      />
      {provider !== "google" && (
        <TextInput
          label={whereLabel}
          placeholder={wherePh}
          value={where}
          onChange={(e) => setWhere(e.currentTarget.value)}
          required
        />
      )}
      {saml && (
        <>
          <Alert color="yellow">
            SAML has been tested only against sample responses, not a real provider. Use "Test sign-in" before turning it on, and keep another way in.
          </Alert>
          <TextInput label="Sign-in address (SSO URL)" placeholder="https://login.example.com/saml2" value={ssoUrl} onChange={(e) => setSsoUrl(e.currentTarget.value)} required />
          <Textarea
            label="Provider certificate (PEM)"
            description="Stored encrypted. Leave empty to keep the saved one."
            placeholder="-----BEGIN CERTIFICATE-----"
            value={cert}
            onChange={(e) => setCert(e.currentTarget.value)}
            autosize
            minRows={3}
            maxRows={8}
          />
          <TextInput label="Groups attribute name" value={groupsAttr} onChange={(e) => setGroupsAttr(e.currentTarget.value)} maw={360} />
        </>
      )}
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm" style={saml ? { display: "none" } : undefined}>
        <TextInput
          label="Application (client) ID"
          value={clientId}
          onChange={(e) => setClientId(e.currentTarget.value)}
          required
        />
        <PasswordInput
          label="Client secret"
          placeholder={
            cur ? `stored (…${cur.secret_last4}); leave empty to keep` : ""
          }
          description="Stored encrypted; never shown again"
          value={secret}
          onChange={(e) => setSecret(e.currentTarget.value)}
          autoComplete="off"
        />
      </SimpleGrid>
      <Stack gap={6}>
        <Text size="sm" fw={500} c={C.body}>
          Groups → Captain roles{" "}
          <Text span c="dimmed">
            (optional: roles given on the Users page also count)
          </Text>
        </Text>
        {groups.map((g, i) => (
          <Group key={i} gap="xs" wrap="nowrap">
            <TextInput
              placeholder={
                provider === "entra" ? "group object ID" : "group name"
              }
              value={g.group}
              onChange={(e) =>
                setGroups(
                  groups.map((x, j) =>
                    j === i ? { ...x, group: e.currentTarget.value } : x,
                  ),
                )
              }
              style={{ flex: 1 }}
            />
            <MultiSelect
              data={ROLES.map((r) => ({
                value: r,
                label: roleText([r], false),
              }))}
              value={g.roles}
              onChange={(roles) =>
                setGroups(groups.map((x, j) => (j === i ? { ...x, roles } : x)))
              }
              style={{ flex: 1 }}
            />
            <ActionIcon
              variant="subtle"
              color="red"
              aria-label="Remove"
              onClick={() => setGroups(groups.filter((_, j) => j !== i))}
            >
              <IconTrash size={16} />
            </ActionIcon>
          </Group>
        ))}
        <Button
          size="xs"
          variant="subtle"
          leftSection={<IconPlus size={14} />}
          onClick={() => setGroups([...groups, { group: "", roles: [] }])}
          w="fit-content"
        >
          Add a group
        </Button>
      </Stack>
      <Group>
        <Button
          variant="default"
          loading={busy === "save"}
          disabled={
            saml
              ? !where.trim() || !ssoUrl.trim() || (!cur?.idp_sso_url && !cert.trim())
              : !clientId.trim() ||
                (provider !== "google" && !where.trim()) ||
                (!cur && secret.trim().length < 16)
          }
          onClick={() =>
            run("save", async () => {
              if (saml) {
                await api.put("/sso/settings", {
                  provider,
                  idp_entity_id: where.trim(),
                  idp_sso_url: ssoUrl.trim(),
                  idp_cert_pem: cert.trim() || null,
                  groups_attribute: groupsAttr.trim() || "groups",
                  group_roles: Object.fromEntries(
                    groups.filter((g) => g.group.trim() && g.roles.length).map((g) => [g.group.trim(), g.roles]),
                  ),
                });
                setCert("");
                notifyOk("Saved. Now test the sign-in.");
                return;
              }
              await api.put("/sso/settings", {
                provider,
                issuer: issuerOf(provider, where),
                client_id: clientId.trim(),
                client_secret: secret.trim() || null,
                group_roles: Object.fromEntries(
                  groups
                    .filter((g) => g.group.trim() && g.roles.length)
                    .map((g) => [g.group.trim(), g.roles]),
                ),
              });
              setSecret("");
              notifyOk("Saved. Now test the sign-in.");
            })
          }
        >
          Save
        </Button>
        <Button
          variant="default"
          leftSection={<IconPlugConnected size={16} />}
          disabled={!v.draft}
          loading={busy === "check"}
          onClick={() =>
            run("check", async () => {
              await api.post("/sso/check");
              notifyOk("Captain can reach your provider");
            })
          }
        >
          Check connection
        </Button>
      </Group>
      <StepTitle n={3}>Test, then turn on</StepTitle>
      <List size="sm" c="dimmed">
        <List.Item>
          Test sign-in takes you to your provider and back. Sign in with your
          own account: you stay signed in here either way.
        </List.Item>
        <List.Item>
          Turning SSO on ends one-time and email-link sign-ins; you then sign in
          with SSO.
        </List.Item>
      </List>
      <Group>
        <Button
          component="a"
          href="/admin/v1/auth/login?test=1"
          variant="default"
          leftSection={<IconLogin size={16} />}
          disabled={!v.draft}
        >
          Test sign-in
        </Button>
        {tested && (
          <StatusBadge tone="good" icon={IconCheck} size="sm">
            Tested by {v.draft?.tested_by}
          </StatusBadge>
        )}
        {!v.on && (
          <Button
            color="green"
            leftSection={<IconPower size={16} />}
            disabled={!tested}
            loading={busy === "on"}
            onClick={() =>
              run("on", async () => {
                await api.post("/sso/turn-on");
                window.location.href = "/"; // this session has ended: sign in with SSO
              })
            }
          >
            Turn on SSO
          </Button>
        )}
        {v.on && (
          <>
            {tested && v.draft?.tested_at !== v.active?.tested_at && (
              <Button
                color="green"
                loading={busy === "on"}
                onClick={() =>
                  run("on", async () => {
                    await api.post("/sso/turn-on");
                    notifyOk("New SSO settings are in use");
                  })
                }
              >
                Use the new settings
              </Button>
            )}
            <Button
              color="red"
              variant="subtle"
              loading={busy === "off"}
              onClick={() =>
                window.confirm(
                  "Turn SSO off? Everyone's SSO sign-in ends, including yours. You then need a new one-time link from Stixis, or an email sign-in link.",
                ) &&
                run("off", async () => {
                  await api.post("/sso/turn-off");
                  window.location.href = "/";
                })
              }
            >
              Turn SSO off
            </Button>
          </>
        )}
      </Group>
    </Stack>
  );
}
