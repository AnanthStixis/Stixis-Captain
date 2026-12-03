import { Box, Button, Grid, SimpleGrid, Stack, Text, Tooltip } from "@mantine/core";
import { IconActivity, IconArrowRight, IconBuilding, IconCircleCheck, IconHeartbeat, IconHistory, IconUsers, IconAlertTriangle } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { api } from "../api";
import { PageHeader, QueryState } from "../components/common";
import { EmptyState, IconTile, KpiCard, RankBar, Section, StatusBadge } from "../components/ui";
import { ago, when } from "../format";
import { C, TONES } from "../theme";

interface Dashboard {
  companies: number;
  status: { onboarding: number; active: number; suspended: number };
  health: { healthy: number; problem: number; not_installed: number; not_checked: number };
  pipeline: { added: number; address_set: number; bootstrapped: number; healthy: number };
  totals: { users: number; org_admins: number; active_keys: number; calls_last_7_days: number };
  needs_attention: { code: string; name: string; reason: string }[];
  top_usage: { code: string; name: string; calls_last_7_days: number }[];
  recent_changes: { when: string; headline: string }[];
}

const STEPS: [keyof Dashboard["pipeline"], string][] = [
  ["added", "Added"],
  ["address_set", "Install connected"],
  ["bootstrapped", "Org admin invited"],
  ["healthy", "Healthy"],
];

const toCompanies = (
  <Button component={Link} to="/companies" variant="subtle" size="compact-sm" rightSection={<IconArrowRight size={14} />}>
    Companies
  </Button>
);

export function StixisDashboardPage() {
  const q = useQuery({ queryKey: ["stixis-dashboard"], queryFn: () => api.get<Dashboard>("/companies/dashboard"), refetchInterval: 60_000 });
  const d = q.data;
  const maxUse = Math.max(1, ...(d?.top_usage.map((u) => u.calls_last_7_days) ?? [1]));
  return (
    <>
      <PageHeader
        title="Dashboard"
        description="All companies on Captain at a glance. Built from each company's health check (counts only); no company's AI activity or evidence comes here."
      />
      <QueryState isLoading={q.isLoading} error={q.error}>
        {d && (
          <Stack gap="lg">
            <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
              <KpiCard
                label="Companies"
                icon={IconBuilding}
                value={d.companies.toLocaleString()}
                note={`${d.status.active} active · ${d.status.onboarding} onboarding · ${d.status.suspended} suspended`}
              />
              <KpiCard
                label="Healthy installs"
                icon={IconHeartbeat}
                value={d.health.healthy.toLocaleString()}
                valueColor={TONES.good.text}
                note={d.health.problem ? `${d.health.problem} with a problem` : "No problems"}
              />
              <KpiCard label="People on Captain" icon={IconUsers} value={d.totals.users.toLocaleString()} note={`${d.totals.org_admins} org ${d.totals.org_admins === 1 ? "admin" : "admins"}`} />
              <KpiCard
                label="AI uses, 7 days"
                icon={IconActivity}
                value={d.totals.calls_last_7_days.toLocaleString()}
                note={`${d.totals.active_keys.toLocaleString()} Captain keys in use`}
              />
            </SimpleGrid>
            <Grid gutter={20}>
              <Grid.Col span={{ base: 12, lg: 6 }}>
                <Section title="Onboarding" description="How far each company has got" h="100%">
                  <Stack gap={14}>
                    {STEPS.map(([k, label]) => (
                      <RankBar key={k} label={label} value={d.pipeline[k]} max={d.companies} display={`${d.pipeline[k]} of ${d.companies}`} />
                    ))}
                  </Stack>
                </Section>
              </Grid.Col>
              <Grid.Col span={{ base: 12, lg: 6 }}>
                <Section flush title="Needs attention" actions={toCompanies} h="100%">
                  {d.needs_attention.length === 0 ? (
                    <EmptyState title="All companies are fine" icon={IconCircleCheck} />
                  ) : (
                    <Box>
                      {d.needs_attention.map((a, n) => (
                        <Box
                          key={a.code + a.reason}
                          component={Link}
                          to="/companies"
                          className="cp-row"
                          style={{ alignItems: "center", ...(n === 0 ? { borderTop: 0 } : {}) }}
                        >
                          <IconTile icon={IconAlertTriangle} tone="serious" />
                          <Text size="sm" fw={500} c={C.heading} style={{ flex: 1, minWidth: 0 }} truncate>
                            {a.name}
                          </Text>
                          <StatusBadge tone="serious" size="sm">
                            {a.reason}
                          </StatusBadge>
                        </Box>
                      ))}
                    </Box>
                  )}
                </Section>
              </Grid.Col>
              <Grid.Col span={{ base: 12, lg: 6 }}>
                <Section title="Most AI use" description="Calls in the last 7 days" h="100%">
                  {d.top_usage.length === 0 ? (
                    <EmptyState title="No usage reported yet" icon={IconActivity} />
                  ) : (
                    <Stack gap={14}>
                      {d.top_usage.map((u) => (
                        <RankBar key={u.code} label={u.name} value={u.calls_last_7_days} max={maxUse} />
                      ))}
                    </Stack>
                  )}
                </Section>
              </Grid.Col>
              <Grid.Col span={{ base: 12, lg: 6 }}>
                <Section flush title="Recent changes" h="100%">
                  {d.recent_changes.length === 0 ? (
                    <EmptyState title="No company changes yet" icon={IconHistory} />
                  ) : (
                    <Box>
                      {d.recent_changes.map((r, i) => (
                        <Box key={i} className="cp-row" style={{ alignItems: "flex-start", ...(i === 0 ? { borderTop: 0 } : {}) }}>
                          <Text size="sm" c={C.body} style={{ flex: 1, minWidth: 0 }}>
                            {r.headline}
                          </Text>
                          <Tooltip label={when(r.when)}>
                            <Text fz={12} c="dimmed" style={{ whiteSpace: "nowrap" }}>
                              {ago(r.when)}
                            </Text>
                          </Tooltip>
                        </Box>
                      ))}
                    </Box>
                  )}
                </Section>
              </Grid.Col>
            </Grid>
          </Stack>
        )}
      </QueryState>
    </>
  );
}
