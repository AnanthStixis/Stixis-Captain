import { Alert, Box, Button, Checkbox, Group, MultiSelect, ScrollArea, Select, SimpleGrid, Stack, Table, TagsInput, Text, TextInput } from "@mantine/core";
import { IconFlask, IconInfoCircle, IconListCheck, IconShieldCheck } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, type PolicyInfo, type SimulationResult } from "../api";
import { DecisionBadge, PageHeader, QueryState, TierBadge, notifyError } from "../components/common";
import { AttributesInput, textToAttributes } from "../components/Attributes";
import { Code, EmptyState, Section, StatusBadge } from "../components/ui";
import { C } from "../theme";
import { AUTONOMY_NAME } from "./Register";

const TIERS = [
  { value: "TIER_1", label: "Tier 1 · Critical" },
  { value: "TIER_2", label: "Tier 2 · High" },
  { value: "TIER_3", label: "Tier 3 · Medium" },
  { value: "TIER_4", label: "Tier 4 · Low" },
];
const AUTONOMY = ["A0", "A1", "A2", "A3", "A4"].map((v) => ({ value: v, label: `${v} · ${AUTONOMY_NAME[v] ?? v}` }));
const CHANNELS = ["API", "SDK", "MCP", "IDE", "BROWSER", "HOOK", "DESKTOP"];
const ACTIONS = [
  { value: "MODEL_CALL", label: "Call a model" },
  { value: "TOOL_CALL", label: "Run a tool" },
];
const FINDINGS = ["PII", "SECRET", "INJECTION", "UNSAFE", "PERSONAL_USE", "NOT_WORK_RELATED", "BANNED_TERM", "SIZE_LIMIT"];

function cell(v: unknown): string {
  if (Array.isArray(v)) return v.join(", ") || "none";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return v === undefined || v === null ? "–" : String(v);
}
const heading = (c: string) => {
  const t = c.replaceAll("_", " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
};

export function PolicyPage() {
  const q = useQuery({ queryKey: ["policy"], queryFn: () => api.get<PolicyInfo>("/policy"), retry: false });
  const [tier, setTier] = useState("TIER_3");
  const [autonomy, setAutonomy] = useState("A2");
  const [channel, setChannel] = useState("API");
  const [action, setAction] = useState("MODEL_CALL");
  const [model, setModel] = useState("claude-sonnet");
  const [allowedModels, setAllowedModels] = useState("claude-sonnet");
  const [tool, setTool] = useState("");
  const [impact, setImpact] = useState<string | null>(null);
  const [findings, setFindings] = useState<string[]>([]);
  const [highRisk, setHighRisk] = useState(false);
  const [roles, setRoles] = useState<string[]>([]);
  const [personAttrs, setPersonAttrs] = useState("");
  const [systemAttrs, setSystemAttrs] = useState("");
  const sim = useMutation({
    mutationFn: () =>
      api.post<SimulationResult>("/policy/simulate", {
        roles,
        person_attributes: textToAttributes(personAttrs).attributes,
        system_attributes: textToAttributes(systemAttrs).attributes,
        tier,
        autonomy,
        channel,
        action,
        model: action === "MODEL_CALL" ? model : null,
        tool: action === "TOOL_CALL" && tool ? tool : null,
        tool_impact: action === "TOOL_CALL" ? impact : null,
        allowed_models: allowedModels.split(",").map((s) => s.trim()).filter(Boolean),
        allowed_tools: tool ? [tool] : [],
        high_risk: highRisk,
        findings: findings.map((type) => ({ type, score: 0.9 })),
      }),
    onError: notifyError,
  });
  const tiers = q.data?.tiers ?? {};
  const columns = Array.from(new Set(Object.values(tiers).flatMap((t) => Object.keys(t))));
  const bundle = q.data?.bundle;
  const rules = q.data?.attribute_rules ?? [];

  return (
    <>
      <PageHeader title="Policy" description="The policy that is active right now, and a safe way to ask what it would decide. Nothing here executes, charges or records anything." />
      <Stack gap="lg">
        <Alert color="blue" icon={<IconInfoCircle size={18} />} title="How policy changes are made">
          Policy is changed in the repository, reviewed by two named approvers, signed, and deployed as a signed bundle; OPA refuses an unsigned or altered one (ADR-003). Rolling back means deploying the previous signed bundle. This page shows what is active and lets you test it; it cannot change it.
        </Alert>
        <Section
          flush
          title="Active policy"
          description="The checks each risk level gets."
          actions={
            bundle && (
              <StatusBadge tone="info" icon={IconShieldCheck}>
                {cell(bundle.name)} @ {cell(bundle.version)}
              </StatusBadge>
            )
          }
        >
          <QueryState isLoading={q.isLoading} error={q.error}>
            {Object.keys(tiers).length === 0 ? (
              <EmptyState title="No policy details to show" icon={IconShieldCheck} />
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={900}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Risk level</Table.Th>
                      {columns.map((c) => (
                        <Table.Th key={c}>{heading(c)}</Table.Th>
                      ))}
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {Object.entries(tiers).map(([name, t]) => (
                      <Table.Tr key={name}>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          <Group gap={8} wrap="nowrap">
                            <Text size="sm" fw={500} c={C.heading}>
                              {name.replace("TIER_", "Tier ")}
                            </Text>
                            <TierBadge value={name} />
                          </Group>
                        </Table.Td>
                        {columns.map((c) => (
                          <Table.Td key={c}>{cell(t[c])}</Table.Td>
                        ))}
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Section>
        <Section
          flush
          title="Attribute rules"
          description="Rules on who is asking, which AI system and what is asked, for example a department, location or data classification. They are checked after the model and tool lists; the first rule that matches decides."
        >
          <QueryState isLoading={q.isLoading} error={q.error}>
            {rules.length === 0 ? (
              <EmptyState title="No attribute rules" icon={IconListCheck}>
                Add them to the policy repository (attribute_rules in policies/captain/data.json), then give people and AI systems the attributes they test on the Users and AI register pages.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={760}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Rule</Table.Th>
                      <Table.Th>When</Table.Th>
                      <Table.Th>Then</Table.Th>
                      <Table.Th>Message people see</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rules.map((r) => (
                      <Table.Tr key={r.id}>
                        <Table.Td>
                          <Code>{r.id}</Code>
                          {r.description && (
                            <Text fz={12} c="dimmed" mt={4}>
                              {r.description}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{r.summary}</Text>
                        </Table.Td>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          <StatusBadge tone={r.effect === "block" ? "crit" : "warn"} size="sm">
                            {r.effect === "block" ? "Block" : "Hold tool calls for approval"}
                          </StatusBadge>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{r.message}</Text>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Section>
        <Section title="What would the policy decide?" description="Describe a request and see the decision. Nothing is executed, charged or recorded.">
          <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md" verticalSpacing="md">
            <Select label="Risk level" data={TIERS} value={tier} onChange={(v) => setTier(v ?? "TIER_3")} allowDeselect={false} />
            <Select label="Autonomy" data={AUTONOMY} value={autonomy} onChange={(v) => setAutonomy(v ?? "A2")} allowDeselect={false} />
            <Select label="Channel" data={CHANNELS} value={channel} onChange={(v) => setChannel(v ?? "API")} allowDeselect={false} />
            <Select label="Action" data={ACTIONS} value={action} onChange={(v) => setAction(v ?? "MODEL_CALL")} allowDeselect={false} />
            {action === "MODEL_CALL" ? (
              <>
                <TextInput label="Model requested" description="Exactly as the app asks for it" value={model} onChange={(e) => setModel(e.currentTarget.value)} />
                <TextInput label="Models the system may use" description="Comma separated" value={allowedModels} onChange={(e) => setAllowedModels(e.currentTarget.value)} />
              </>
            ) : (
              <>
                <TextInput label="Tool" placeholder="server.tool_name" value={tool} onChange={(e) => setTool(e.currentTarget.value)} />
                <Select label="Tool impact" data={["low", "high"]} value={impact} onChange={setImpact} clearable placeholder="Unknown (treated as high)" />
              </>
            )}
            <MultiSelect label="Content findings" description="What the guardrails found" data={FINDINGS} value={findings} onChange={setFindings} />
            <Checkbox label="EU AI Act high-risk system" mt={{ base: 0, sm: 34 }} checked={highRisk} onChange={(e) => setHighRisk(e.currentTarget.checked)} />
          </SimpleGrid>
          {rules.length > 0 && (
            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md" mt="md">
              <AttributesInput
                value={personAttrs}
                onChange={setPersonAttrs}
                description="The person asking"
                placeholder={"department = HR\nlocation = DE"}
              />
              <AttributesInput
                value={systemAttrs}
                onChange={setSystemAttrs}
                description="The AI system"
                placeholder="data_classification = restricted"
              />
              <TagsInput label="Roles of the person" description="Press Enter after each" value={roles} onChange={setRoles} />
            </SimpleGrid>
          )}
          <Group mt="lg">
            <Button leftSection={<IconFlask size={16} />} onClick={() => sim.mutate()} loading={sim.isPending}>
              Ask the policy
            </Button>
          </Group>
          {sim.data && (
            <Box mt="lg" p={16} style={{ background: C.subtle, border: `1px solid ${C.line}`, borderRadius: 10 }}>
              <Group gap="sm" mb={8} wrap="wrap">
                <DecisionBadge value={sim.data.decision} />
                <Code>{sim.data.reason_code}</Code>
                <Text fz={12} c="dimmed">
                  {sim.data.policy_bundle}@{sim.data.policy_version}
                </Text>
              </Group>
              <Text size="sm" c={C.body}>
                {sim.data.explanation}
              </Text>
              {sim.data.limits && Object.keys(sim.data.limits).length > 0 && (
                <Text fz={12} c={C.secondary} mt={6}>
                  Limits: {Object.entries(sim.data.limits).map(([k, v]) => `${k} = ${cell(v)}`).join(" · ")}
                </Text>
              )}
              <Text fz={12} c="dimmed" mt={6}>
                Simulated: nothing was executed, charged or recorded.
              </Text>
            </Box>
          )}
        </Section>
      </Stack>
    </>
  );
}
