import {
  ActionIcon,
  Alert,
  Autocomplete,
  Button,
  Checkbox,
  Group,
  Menu,
  Modal,
  MultiSelect,
  NumberInput,
  ScrollArea,
  Select,
  Stack,
  Table,
  Text,
  Anchor,
  VisuallyHidden,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconCircleDashed,
  IconCoin,
  IconDots,
  IconPencil,
  IconPlayerPlay,
  IconPlus,
  IconPower,
  IconStack2,
  IconTrash,
} from "@tabler/icons-react";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { api, type RegisterEntry } from "../api";
import { SafeDeleteModal } from "../components/SafeDelete";
import { can, useMe } from "../App";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
} from "../components/common";
import { Code, EmptyState, LineTabs, Section, StatusBadge } from "../components/ui";
import { C, type Tone } from "../theme";

type Row = Record<string, unknown>;
interface Price {
  model: string;
  input_usd_per_m: number;
  output_usd_per_m: number;
  /** Media (ADR-012): image models without token usage, and speech. */
  usd_per_image?: number | null;
  usd_per_m_chars?: number | null;
}

/** The media part of a price, e.g. "$0.04 per image", or "" when there is none. */
export function mediaPrice(p: Price | undefined): string {
  const parts: string[] = [];
  if (p?.usd_per_image != null) parts.push(`$${p.usd_per_image} per image`);
  if (p?.usd_per_m_chars != null) parts.push(`$${p.usd_per_m_chars} per 1M characters`);
  return parts.join(" · ");
}

const KINDS: { value: string; label: string; about: string }[] = [
  { value: "model", label: "Models", about: "The models people may use, and what they cost per million tokens." },
  { value: "route", label: "Routes", about: "Where Captain sends each model name, in order (later ones are fallbacks)." },
  { value: "provider", label: "Providers", about: "The AI providers Captain can reach. Their keys are managed on the AI keys page." },
  { value: "server", label: "MCP servers", about: "The MCP servers agents may call through Captain." },
  { value: "tool", label: "Tools", about: "The tools on those servers, with their impact and risk." },
];

const COLUMNS: Record<string, string[]> = {
  provider: ["id", "kind", "region", "base_url", "credential_ref", "active"],
  model: [
    "alias",
    "provider_id",
    "provider_model",
    "region",
    "capabilities",
    "active",
  ],
  route: ["alias", "targets", "max_retries"],
  server: ["id", "url", "transport", "owner_id", "active"],
  tool: ["name", "server_id", "impact", "risk", "read_only", "active"],
};
const HEAD: Record<string, string> = {
  id: "Name",
  kind: "Kind",
  region: "Region",
  base_url: "Address",
  credential_ref: "Credential",
  active: "Status",
  alias: "Model",
  provider_id: "Provider",
  provider_model: "Name at the provider",
  capabilities: "It can",
  targets: "Sends to",
  max_retries: "Retries",
  url: "Address",
  transport: "Transport",
  owner_id: "Owner",
  name: "Tool",
  server_id: "MCP server",
  impact: "Impact",
  risk: "Risk",
  read_only: "Read only",
};
const CODE_COLS = new Set(["provider_id", "provider_model", "credential_ref", "server_id", "url", "base_url"]);
const CAP_LABEL: Record<string, string> = { chat: "Chat", streaming: "Streaming", tools: "Tools", vision: "Images" };

function cell(c: string, v: unknown, first: boolean): ReactNode {
  const dash = (
    <Text span size="sm" c="dimmed">
      —
    </Text>
  );
  if (c === "active")
    return v === false ? (
      <StatusBadge tone="neutral" icon={IconCircleDashed} size="sm">
        Off
      </StatusBadge>
    ) : (
      <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
        On
      </StatusBadge>
    );
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (v == null || v === "") return dash;
  if (Array.isArray(v)) {
    if (c === "capabilities")
      return (
        <Group gap={4}>
          {v.map((x) => (
            <StatusBadge key={String(x)} tone="neutral" size="sm">
              {CAP_LABEL[String(x)] ?? String(x)}
            </StatusBadge>
          ))}
        </Group>
      );
    return v.length ? v.map(String).join(" → ") : dash;
  }
  if (first)
    return (
      <Text span size="sm" fw={500} c={C.heading}>
        {String(v)}
      </Text>
    );
  if (c === "impact" || c === "risk") {
    const t = String(v).toLowerCase();
    const tone: Tone = t === "critical" ? "crit" : t === "high" ? "serious" : t === "medium" ? "warn" : "neutral";
    return (
      <StatusBadge tone={tone} size="sm">
        {t.charAt(0).toUpperCase() + t.slice(1)}
      </StatusBadge>
    );
  }
  if (CODE_COLS.has(c)) return <Code>{String(v)}</Code>;
  return String(v);
}

const optionalNumber = (v: number | string | undefined) =>
  v === undefined || v === "" ? null : Number(v);

const setPrice = (
  alias: string,
  input: number | string,
  output: number | string,
  media: { perImage?: number | string; perMChars?: number | string } = {},
) =>
  api.put(`/prices/${encodeURIComponent(alias)}`, {
    input_usd_per_m: Number(input),
    output_usd_per_m: Number(output),
    usd_per_image: optionalNumber(media.perImage),
    usd_per_m_chars: optionalNumber(media.perMChars),
  });

export function RegistryPage() {
  const me = useMe().data;
  const write = can(me, "register:write");
  const [kind, setKind] = useState("model");
  const [adding, setAdding] = useState(false);
  const [pricing, setPricing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [editingModel, setEditingModel] = useState<Row | null>(null);
  const [switching, setSwitching] = useState<Row | null>(null);
  const qc = useQueryClient();
  // Models, MCP servers and tools can be edited / switched off here. Providers are
  // managed on AI keys; routes follow their models.
  const manageable = kind === "model" || kind === "server" || kind === "tool";
  const idOf = (r: Row) => String(kind === "tool" ? r.name : kind === "model" ? r.alias : r.id);
  const switchOn = async (r: Row) => {
    try {
      await api.put(`/registry/${kind}`, { ...r, active: true });
      notifyOk(`${idOf(r)} is switched on again`);
      await qc.invalidateQueries({ queryKey: ["registry"] });
    } catch (e) {
      notifyError(e);
    }
  };
  const lists = useQueries({
    queries: KINDS.map((k) => ({
      queryKey: ["registry", k.value],
      queryFn: () => api.get<Row[]>(`/registry/${k.value}`),
    })),
  });
  const at = Math.max(0, KINDS.findIndex((k) => k.value === kind));
  const q = lists[at]!;
  const meta = KINDS[at]!;
  const prices = useQuery({
    queryKey: ["prices"],
    queryFn: () => api.get<Price[]>("/prices"),
  });
  const priceOf = (m: unknown) => prices.data?.find((p) => p.model === m);
  const cols = COLUMNS[kind] ?? [];
  const rows = q.data ?? [];
  return (
    <>
      <PageHeader
        title="Models & tools"
        description="The AI models your company may use, how Captain reaches them and what they cost. Add a model once; then allow it for your AI uses. Provider keys are entered on the AI keys page."
        actions={
          write && (
            <Button
              leftSection={<IconPlus size={16} />}
              onClick={() => setAdding(true)}
            >
              Add a model
            </Button>
          )
        }
      />
      <Section flush title={meta.label} description={meta.about}>
        <LineTabs
          label="Show"
          value={kind}
          onChange={setKind}
          items={KINDS.map((k, i) => ({ value: k.value, label: k.label, count: lists[i]?.data?.length ?? null }))}
          style={{ paddingLeft: 20, paddingRight: 20 }}
        />
        <QueryState isLoading={q.isLoading} error={q.error}>
          {rows.length === 0 ? (
            <EmptyState
              title={kind === "model" ? "No models yet" : `No ${meta.label.toLowerCase()} registered`}
              icon={IconStack2}
              action={
                kind === "model" &&
                write && (
                  <Button leftSection={<IconPlus size={16} />} onClick={() => setAdding(true)}>
                    Add a model
                  </Button>
                )
              }
            >
              {kind === "model" ? "Add the models people may use; each needs a price before it can be called." : undefined}
            </EmptyState>
          ) : (
            <ScrollArea>
              <Table highlightOnHover miw={760}>
                <Table.Thead>
                  <Table.Tr>
                    {cols.map((c) => (
                      <Table.Th key={c}>{HEAD[c] ?? c.replaceAll("_", " ")}</Table.Th>
                    ))}
                    {kind === "model" && <Table.Th>Price per 1M tokens (in · out)</Table.Th>}
                    {write && manageable && (
                      <Table.Th w={56}>
                        <VisuallyHidden>Actions</VisuallyHidden>
                      </Table.Th>
                    )}
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((r, i) => {
                    const p = priceOf(r.alias);
                    const off = r.active === false;
                    return (
                      <Table.Tr key={i}>
                        {cols.map((c, n) => (
                          <Table.Td key={c}>{cell(c, r[c], n === 0)}</Table.Td>
                        ))}
                        {kind === "model" && (
                          <Table.Td style={{ whiteSpace: "nowrap" }}>
                            {p ? (
                              <Text span size="sm" className="tnum">
                                ${p.input_usd_per_m} · ${p.output_usd_per_m}
                                {mediaPrice(p) && (
                                  <Text span size="xs" c="dimmed" display="block">
                                    {mediaPrice(p)}
                                  </Text>
                                )}
                              </Text>
                            ) : (
                              <StatusBadge tone="crit" icon={IconAlertTriangle} size="sm">
                                No price: calls refused
                              </StatusBadge>
                            )}
                          </Table.Td>
                        )}
                        {write && manageable && (
                          <Table.Td>
                            <Menu position="bottom-end" width={200}>
                              <Menu.Target>
                                <ActionIcon variant="subtle" color="gray" aria-label={`Actions for ${idOf(r)}`}>
                                  <IconDots size={18} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                {kind === "model" && (
                                  <Menu.Item leftSection={<IconCoin size={16} />} onClick={() => setPricing(String(r.alias))}>
                                    Set price
                                  </Menu.Item>
                                )}
                                {kind === "model" && !off && (
                                  <Menu.Item leftSection={<IconPencil size={16} />} onClick={() => setEditingModel(r)}>
                                    Edit
                                  </Menu.Item>
                                )}
                                {off ? (
                                  <Menu.Item leftSection={<IconPlayerPlay size={16} />} onClick={() => void switchOn(r)}>
                                    Switch on
                                  </Menu.Item>
                                ) : (
                                  <>
                                    {kind === "model" && <Menu.Divider />}
                                    {kind === "model" ? (
                                      <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={() => setDeleting(String(r.alias))}>
                                        Delete
                                      </Menu.Item>
                                    ) : (
                                      <Menu.Item color="red" leftSection={<IconPower size={16} />} onClick={() => setSwitching(r)}>
                                        Switch off
                                      </Menu.Item>
                                    )}
                                  </>
                                )}
                              </Menu.Dropdown>
                            </Menu>
                          </Table.Td>
                        )}
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          )}
        </QueryState>
      </Section>
      {adding && <AddModel onClose={() => setAdding(false)} />}
      {editingModel && (
        <EditModel model={editingModel} onClose={() => setEditingModel(null)} />
      )}
      {switching && (
        <SafeDeleteModal
          what={`${kind === "tool" ? "the tool" : "the MCP server"} ${idOf(switching)}`}
          actionLabel="Switch off"
          checkPath={`/registry/${kind}/${encodeURIComponent(idOf(switching))}/delete-check`}
          deletePath={`/registry/${kind}/${encodeURIComponent(idOf(switching))}`}
          effect="Agents can no longer call it. It is kept and can be switched on again."
          onClose={() => setSwitching(null)}
          onDeleted={() => qc.invalidateQueries({ queryKey: ["registry"] })}
        />
      )}
      {deleting && (
        <SafeDeleteModal
          what={`the model ${deleting}`}
          checkPath={`/registry/model/${encodeURIComponent(deleting)}/delete-check`}
          deletePath={`/registry/model/${encodeURIComponent(deleting)}`}
          onClose={() => setDeleting(null)}
          onDeleted={() => qc.invalidateQueries({ queryKey: ["registry"] })}
        />
      )}
      {pricing && (
        <SetPrice
          alias={pricing}
          current={priceOf(pricing)}
          onClose={() => setPricing(null)}
        />
      )}
    </>
  );
}

/** Dollars per million tokens, as on the provider's pricing page. */
function PriceFields({
  input,
  output,
  onInput,
  onOutput,
  source,
}: {
  input: number | string;
  output: number | string;
  onInput: (v: number | string) => void;
  onOutput: (v: number | string) => void;
  source?: string | null;
}) {
  const [change, setChange] = useState(false);
  if (source && !change)
    return (
      <Stack gap={4}>
        <Text size="sm" fw={500}>
          Price (US$ per million tokens)
        </Text>
        <Group gap="lg">
          <Text size="sm">
            Input <b>${String(input)}</b>
          </Text>
          <Text size="sm">
            Output <b>${String(output)}</b>
          </Text>
          <Anchor component="button" size="xs" onClick={() => setChange(true)}>
            Different price in your contract?
          </Anchor>
        </Group>
        <Text size="xs" c="dimmed">
          Loaded automatically: {source}.
        </Text>
      </Stack>
    );
  return (
    <Stack gap={4}>
      <Text size="sm" fw={500}>
        Price (US$ per million tokens)
      </Text>
      <Text size="xs" c="dimmed">
        From the provider's pricing page. Used for budgets and cost reports;
        calls are refused until a model has a price.
      </Text>
      <Group grow>
        <NumberInput
          label="Input (prompt)"
          placeholder="e.g. 0.15"
          min={0}
          decimalScale={4}
          value={input}
          onChange={onInput}
        />
        <NumberInput
          label="Output (answer)"
          placeholder="e.g. 0.60"
          min={0}
          decimalScale={4}
          value={output}
          onChange={onOutput}
        />
      </Group>
    </Stack>
  );
}

export function SetPrice({
  alias,
  current,
  onClose,
}: {
  alias: string;
  current?: Price;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [input, setInput] = useState<number | string>(
    current?.input_usd_per_m ?? "",
  );
  const [output, setOutput] = useState<number | string>(
    current?.output_usd_per_m ?? "",
  );
  const [perImage, setPerImage] = useState<number | string>(current?.usd_per_image ?? "");
  const [perMChars, setPerMChars] = useState<number | string>(current?.usd_per_m_chars ?? "");
  const [busy, setBusy] = useState(false);
  return (
    <Modal opened onClose={onClose} title={`Price of ${alias}`} centered>
      <Stack>
        <PriceFields
          input={input}
          output={output}
          onInput={setInput}
          onOutput={setOutput}
        />
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            Image and speech models (optional)
          </Text>
          <Text size="xs" c="dimmed">
            For image models that report no tokens (for example dall-e-3), and for text to speech.
            Leave empty for chat models. A price per image is used instead of token prices.
          </Text>
          <Group grow>
            <NumberInput
              label="Per image (US$)"
              placeholder="e.g. 0.04"
              min={0}
              decimalScale={4}
              value={perImage}
              onChange={setPerImage}
            />
            <NumberInput
              label="Per 1M characters (US$)"
              placeholder="e.g. 15"
              min={0}
              decimalScale={4}
              value={perMChars}
              onChange={setPerMChars}
            />
          </Group>
        </Stack>
        <Text size="xs" c="dimmed">
          A new price applies from now on; earlier calls keep the price they
          were costed with.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={input === "" || output === ""}
            onClick={async () => {
              setBusy(true);
              try {
                await setPrice(alias, input, output, { perImage, perMChars });
                notifyOk("Price saved");
                await qc.invalidateQueries({ queryKey: ["prices"] });
                onClose();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

const SUGGESTED: Record<string, string[]> = {
  openai: ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "o3-mini"],
  azure_openai: ["gpt-4o", "gpt-4o-mini"],
  anthropic: ["claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-1"],
};

/** Edit a model: what it can do and which AI uses may use it. The provider and the
 * provider's model name stay (a different model is a new entry); price has its own button. */
function EditModel({ model, onClose }: { model: Row; onClose: () => void }) {
  const qc = useQueryClient();
  const alias = String(model.alias);
  const register = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
  });
  const active = (register.data ?? []).filter((r) => r.active);
  const [caps, setCaps] = useState<string[]>(
    Array.isArray(model.capabilities) ? (model.capabilities as string[]) : ["chat"],
  );
  const [uses, setUses] = useState<string[] | null>(null);
  const chosen = uses ?? active.filter((r) => r.allowed_models.includes(alias)).map((r) => r.id);
  const [busy, setBusy] = useState(false);
  return (
    <Modal opened onClose={onClose} title={`Edit ${alias}`} centered size="lg">
      <Stack>
        <Text size="sm" c="dimmed">
          {String(model.provider_id)} · {String(model.provider_model)}
        </Text>
        <Checkbox.Group label="It can" value={caps} onChange={setCaps}>
          <Group mt={6}>
            <Checkbox value="chat" label="Chat" />
            <Checkbox value="streaming" label="Stream answers" />
            <Checkbox value="tools" label="Use tools" />
            <Checkbox value="vision" label="Read images" />
          </Group>
        </Checkbox.Group>
        <MultiSelect
          label="Allowed for these AI uses"
          description="Removing an AI use here stops its keys from using this model"
          data={active.map((r) => ({ value: r.id, label: r.name }))}
          value={chosen}
          onChange={setUses}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={!caps.includes("chat")}
            onClick={async () => {
              setBusy(true);
              try {
                await api.put("/registry/model", { ...model, capabilities: caps });
                for (const r of active) {
                  const has = r.allowed_models.includes(alias);
                  const want = chosen.includes(r.id);
                  if (has === want) continue;
                  await api.put(`/register/${r.id}`, {
                    entry: {
                      ...r,
                      allowed_models: want
                        ? [...r.allowed_models, alias]
                        : r.allowed_models.filter((m) => m !== alias),
                    },
                    approval_ref: null,
                  });
                }
                notifyOk(`${alias} saved`);
                await qc.invalidateQueries({ queryKey: ["registry"] });
                await qc.invalidateQueries({ queryKey: ["register"] });
                onClose();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** One model = a model entry + a route of the same name + its price (+ allowed on the chosen AI uses). */
export function AddModel({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const providers = useQuery({
    queryKey: ["registry", "provider"],
    queryFn: () => api.get<Row[]>("/registry/provider"),
  });
  const register = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
  });
  const [picked, setProvider] = useState<string | null>(null);
  // Only one provider: pick it for the admin.
  const provider =
    picked ?? (providers.data?.length === 1 ? String(providers.data[0]?.id) : null);
  // The provider's models, fetched live with the stored AI key (dropdown + prices).
  const live = useQuery({
    queryKey: ["provider-models", provider],
    queryFn: () =>
      api.get<{
        models: {
          id: string;
          added_as: string | null;
          suggested_price: {
            input_usd_per_m: number;
            output_usd_per_m: number;
            source: string;
          } | null;
        }[];
      }>(`/ai-keys/${encodeURIComponent(provider ?? "")}/models`),
    enabled: !!provider,
    retry: false,
  });
  const [model, setModel] = useState("");
  const alias = ""; // people use the provider's model name, e.g. gpt-4.1-mini
  const [caps, setCaps] = useState<string[]>(["chat", "streaming", "tools"]);
  const [uses, setUses] = useState<string[] | null>(null);
  const [input, setInput] = useState<number | string>("");
  const [output, setOutput] = useState<number | string>("");
  const [busy, setBusy] = useState(false);
  // Fill the price from the live list once both the model and the list are there.
  const known = live.data?.models.find((x) => x.id === model.trim())?.suggested_price;
  useEffect(() => {
    if (known) {
      setInput(known.input_usd_per_m);
      setOutput(known.output_usd_per_m);
    }
  }, [known]);
  const prov = providers.data?.find((p) => p.id === provider);
  const kindOf = String(prov?.kind ?? "");
  const name = (alias.trim() || model.trim()).toLowerCase();
  const activeUses = (register.data ?? []).filter((r) => r.active);
  const chosenUses = uses ?? activeUses.map((r) => r.id);
  return (
    <Modal opened onClose={onClose} title="Add a model" centered size="lg">
      <Stack>
        {providers.data && providers.data.length === 0 && (
          <Alert color="yellow">
            First add your provider key (OpenAI, Anthropic…) on the AI keys
            page.
          </Alert>
        )}
        <Select
          label="Provider"
          description="From the AI keys page"
          data={(providers.data ?? []).map((p) => ({
            value: String(p.id),
            label: `${String(p.id)} (${String(p.kind)})`,
          }))}
          value={provider}
          onChange={setProvider}
          allowDeselect={false}
        />
        <Group grow align="flex-start">
          <Autocomplete
            label="Model name at the provider"
            description={
              live.isFetching
                ? "Asking the provider for its models…"
                : live.data
                  ? `${live.data.models.length} models from the provider: type to search`
                  : SUGGESTED[kindOf]
                    ? `e.g. ${SUGGESTED[kindOf].join(", ")}`
                    : "Exactly as the provider names it"
            }
            placeholder={provider ? "Search or type a model" : "Pick the provider first"}
            data={
              live.data
                ? live.data.models.map((m) => ({
                    value: m.id,
                    label: m.added_as ? `${m.id} (already added)` : m.id,
                  }))
                : (SUGGESTED[kindOf] ?? [])
            }
            limit={50}
            value={model}
            onChange={(v) => {
              setModel(v);
              const m = live.data?.models.find((x) => x.id === v);
              if (m?.suggested_price) {
                setInput(m.suggested_price.input_usd_per_m);
                setOutput(m.suggested_price.output_usd_per_m);
              }
            }}
            required
          />
        </Group>
        <Checkbox.Group label="It can" value={caps} onChange={setCaps}>
          <Group mt={6}>
            <Checkbox value="chat" label="Chat" />
            <Checkbox value="streaming" label="Stream answers" />
            <Checkbox value="tools" label="Use tools" />
            <Checkbox value="vision" label="Read images" />
          </Group>
        </Checkbox.Group>
        <PriceFields
          key={model}
          input={input}
          output={output}
          onInput={setInput}
          onOutput={setOutput}
          source={
            live.data?.models.find((x) => x.id === model)?.suggested_price
              ?.source
          }
        />
        <MultiSelect
          label="Allow it for these AI uses"
          description="Keys of these AI uses may then use this model"
          data={activeUses.map((r) => ({ value: r.id, label: r.name }))}
          value={chosenUses}
          onChange={setUses}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={
              !provider ||
              !model.trim() ||
              !caps.includes("chat") ||
              input === "" ||
              output === ""
            }
            onClick={async () => {
              setBusy(true);
              try {
                await api.put("/registry/model", {
                  alias: name,
                  provider_id: provider,
                  provider_model: model.trim(),
                  region: String(prov?.region ?? "external"),
                  capabilities: caps,
                });
                await api.put("/registry/route", {
                  alias: name,
                  targets: [name],
                });
                await setPrice(name, input, output);
                for (const r of activeUses.filter(
                  (x) =>
                    chosenUses.includes(x.id) &&
                    !x.allowed_models.includes(name),
                ))
                  await api.put(`/register/${r.id}`, {
                    entry: {
                      ...r,
                      allowed_models: [...r.allowed_models, name],
                    },
                    approval_ref: null,
                  });
                notifyOk(`Model ${name} added`);
                await qc.invalidateQueries({ queryKey: ["registry"] });
                await qc.invalidateQueries({ queryKey: ["register"] });
                await qc.invalidateQueries({ queryKey: ["prices"] });
                onClose();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Add model
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
