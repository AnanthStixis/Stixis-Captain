import { Box, Button, Group, Paper, SimpleGrid, Stack, TagsInput, Text, TextInput, Title } from "@mantine/core";
import { IconArrowRight, IconCheck, IconCircleDashed } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, type Organization } from "../api";
import { can, useMe } from "../App";
import { SsoSetup } from "./SsoSetup";
import { SetupSteps, useReadiness } from "../components/SetupSteps";
import { notifyError, notifyOk, PageHeader, QueryState } from "../components/common";
import { Meter, Section, StatusBadge } from "../components/ui";
import { C, TONES } from "../theme";

/** Onboarding checklist for a new install. The first item is always connecting SSO. */
export function SetupPage() {
  const me = useMe().data;
  const nav = useNavigate();
  const q = useQuery({
    queryKey: ["organization"],
    queryFn: () => api.get<Organization>("/organization"),
  });
  const readiness = useReadiness();
  const steps = readiness.data?.steps ?? [];
  const items = q.data?.checklist_items ?? [];
  const total = steps.length + items.length;
  const done = steps.filter((s) => s.done).length + items.filter((i) => i.done).length;
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <>
      <PageHeader
        title="Set up Captain"
        description="A short checklist to get your company ready. You can come back to it at any time."
      />
      <QueryState isLoading={q.isLoading} error={q.error}>
        <Stack gap="lg">
          {total > 0 && (
            <Paper withBorder p={20}>
              <Group justify="space-between" align="flex-end" mb={12} wrap="nowrap">
                <Box miw={0}>
                  <Text fw={600} c={C.heading}>
                    {done === total ? "Setup is complete" : `${done} of ${total} steps done`}
                  </Text>
                  <Text size="sm" c="dimmed">
                    {done === total
                      ? "Everything is ready. People can use AI through Captain."
                      : "Finish the remaining steps to get everyone using AI through Captain."}
                  </Text>
                </Box>
                <Text fz={28} lh="34px" fw={600} c={done === total ? TONES.good.text : C.heading} className="tnum">
                  {pct}%
                </Text>
              </Group>
              <Meter progress value={pct} label="Setup progress" height={8} />
            </Paper>
          )}
          <Section
            title="Ready for the first AI call"
            description="What every company needs before people can use AI through Captain. Each step opens right here and ticks itself."
          >
            <SetupSteps onKeyStep={() => nav("/keys")} />
          </Section>
          {q.data && <Checklist org={q.data} canWrite={can(me, "org:write")} />}
        </Stack>
      </QueryState>
    </>
  );
}

function Checklist({
  org,
  canWrite,
}: {
  org: Organization;
  canWrite: boolean;
}) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const save = async (patch: Partial<Organization>, msg: string) => {
    const m = { ...org, ...patch };
    try {
      await api.put("/organization", {
        company_name: m.company_name,
        legal_name: m.legal_name,
        domains: m.domains,
        country: m.country,
        industry: m.industry,
        contacts: m.contacts,
        adopters: m.adopters,
        checklist: m.checklist,
      });
      notifyOk(msg);
      await qc.invalidateQueries({ queryKey: ["organization"] });
    } catch (e) {
      notifyError(e);
    }
  };
  return (
    <Stack gap="lg">
      {org.checklist_items.map((item) => (
        <Paper key={item.key} withBorder p={20}>
          <Group align="flex-start" wrap="nowrap" gap={14}>
            <Box
              aria-hidden
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                flex: "none",
                width: 32,
                height: 32,
                borderRadius: "50%",
                background: item.done ? TONES.good.bg : C.page,
                color: item.done ? TONES.good.text : C.muted,
              }}
            >
              {item.done ? <IconCheck size={17} stroke={2.4} /> : <IconCircleDashed size={17} />}
            </Box>
            <Stack gap="sm" style={{ flex: 1, minWidth: 0 }}>
              <Group justify="space-between" wrap="nowrap" gap="sm" mt={4}>
                <Title order={3} fz={16} lh="24px">
                  {item.label}
                </Title>
                {item.done ? (
                  <StatusBadge tone="good" size="sm">
                    Done
                  </StatusBadge>
                ) : (
                  <StatusBadge tone="neutral" size="sm">
                    To do
                  </StatusBadge>
                )}
              </Group>
              {item.key === "sso" && <SsoStep done={item.done} />}
              {item.key === "profile" && (
                <ProfileStep
                  org={org}
                  canWrite={canWrite}
                  onSave={(p) =>
                    save(
                      { ...p, checklist: { ...org.checklist, profile: true } },
                      "Company profile saved",
                    )
                  }
                />
              )}
              {item.key === "users" && (
                <Stack gap="sm">
                  <Text size="sm" c="dimmed">
                    Add people and give them console roles. Roles add to what
                    your sign-in provider grants.
                  </Text>
                  <Group gap="xs">
                    <Button
                      size="xs"
                      variant="default"
                      rightSection={<IconArrowRight size={14} />}
                      onClick={() => nav("/users")}
                    >
                      Open Users
                    </Button>
                    {canWrite && (
                      <Button
                        size="xs"
                        variant="subtle"
                        onClick={() =>
                          void save(
                            {
                              checklist: { ...org.checklist, users: !item.done },
                            },
                            "Saved",
                          )
                        }
                      >
                        {item.done ? "Mark as not done" : "Mark as done"}
                      </Button>
                    )}
                  </Group>
                </Stack>
              )}
              {item.key === "adopters" && (
                <Stack gap="sm">
                  <Text size="sm" c="dimmed">
                    {org.adopters.length
                      ? `Chosen: ${org.adopters.join(", ")}`
                      : "Nothing chosen yet."}
                  </Text>
                  <Group>
                    <Button
                      size="xs"
                      variant="default"
                      rightSection={<IconArrowRight size={14} />}
                      onClick={() => nav("/connect")}
                    >
                      Choose tools and get downloads
                    </Button>
                  </Group>
                </Stack>
              )}
            </Stack>
          </Group>
        </Paper>
      ))}
    </Stack>
  );
}

function SsoStep(_: { done: boolean }) {
  return <SsoSetup />;
}

function ProfileStep({
  org,
  canWrite,
  onSave,
}: {
  org: Organization;
  canWrite: boolean;
  onSave: (p: Partial<Organization>) => Promise<void>;
}) {
  const [company, setCompany] = useState(org.company_name);
  const [legal, setLegal] = useState(org.legal_name);
  const [domains, setDomains] = useState<string[]>(org.domains);
  const [country, setCountry] = useState(org.country);
  const [industry, setIndustry] = useState(org.industry);
  const [contactName, setContactName] = useState(org.contacts[0]?.name ?? "");
  const [contactEmail, setContactEmail] = useState(
    org.contacts[0]?.email ?? "",
  );
  const [busy, setBusy] = useState(false);
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        const rest = org.contacts.slice(1);
        const contacts =
          contactName && contactEmail
            ? [
                { role: "primary", name: contactName, email: contactEmail },
                ...rest,
              ]
            : rest;
        await onSave({
          company_name: company,
          legal_name: legal,
          domains,
          country,
          industry,
          contacts,
        });
        setBusy(false);
      }}
    >
      <Stack gap="sm">
        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
          <TextInput
            label="Company name"
            value={company}
            onChange={(e) => setCompany(e.currentTarget.value)}
            disabled={!canWrite}
            required
          />
          <TextInput
            label="Legal name"
            value={legal}
            onChange={(e) => setLegal(e.currentTarget.value)}
            disabled={!canWrite}
          />
        </SimpleGrid>
        <TagsInput
          label="Email domains"
          description="For example: acme.com"
          value={domains}
          onChange={setDomains}
          disabled={!canWrite}
        />
        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
          <TextInput
            label="Country"
            value={country}
            onChange={(e) => setCountry(e.currentTarget.value)}
            disabled={!canWrite}
          />
          <TextInput
            label="Industry"
            value={industry}
            onChange={(e) => setIndustry(e.currentTarget.value)}
            disabled={!canWrite}
          />
        </SimpleGrid>
        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
          <TextInput
            label="Primary contact"
            value={contactName}
            onChange={(e) => setContactName(e.currentTarget.value)}
            disabled={!canWrite}
          />
          <TextInput
            label="Contact email"
            type="email"
            value={contactEmail}
            onChange={(e) => setContactEmail(e.currentTarget.value)}
            disabled={!canWrite}
          />
        </SimpleGrid>
        {canWrite && (
          <Group justify="flex-end">
            <Button type="submit" loading={busy}>
              Save profile
            </Button>
          </Group>
        )}
      </Stack>
    </form>
  );
}
