import { Alert, Box, Button, Checkbox, Code, Group, List, Loader, Modal, MultiSelect, Paper, PasswordInput, Select, SimpleGrid, Stack, Table, Text, Title } from "@mantine/core";
import { CopyButton } from "../components/CopyButton";
import { IconActivity, IconAlertTriangle, IconCheck, IconCopy, IconDownload } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState, type ReactNode } from "react";

import { api, download, getBlobUrl, getText, saveFile, type Organization } from "../api";
import { can, useMe } from "../App";
import { notifyError, notifyOk, PageHeader, QueryState } from "../components/common";
import { Section, StatusBadge } from "../components/ui";
import { ago, when } from "../format";
import { C } from "../theme";

interface DownloadItem {
  id: string;
  label: string;
  filename: string;
  note: string;
}

interface AdopterItem {
  id: string;
  name: string;
  group: string;
  governs: string;
  channel: string;
  guide: string;
  calls_last_7_days: number;
  channel_shared: boolean;
  downloads: DownloadItem[];
}

interface AdoptersResponse {
  urls: { gateway: string; mcp: string; core: string; console: string };
  items: AdopterItem[];
}

/** The latest daily report from each person's editor on each computer (ide.reported). */
interface EditorReport {
  who: string;
  editor: string;
  editor_version: string | null;
  extension_version: string | null;
  problems: string[];
  last_report: string;
}

interface EditorReports {
  days: number;
  items: EditorReport[];
  versions: Record<string, number>;
  with_problems: number;
}

export function ConnectToolsPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const write = can(me, "org:write");
  const adopters = useQuery({ queryKey: ["adopters"], queryFn: () => api.get<AdoptersResponse>("/adopters") });
  const org = useQuery({ queryKey: ["organization"], queryFn: () => api.get<Organization>("/organization") });
  // The type of tool, then the tool; the first of each until one is chosen.
  const [type, setType] = useState<string | null>(null);
  const [toolId, setToolId] = useState<string | null>(null);
  const [showEditors, setShowEditors] = useState(false);
  const chosen = new Set(org.data?.adopters ?? []);
  const editors = useQuery({
    queryKey: ["ide-extensions"],
    queryFn: () => api.get<EditorReports>("/ide/extensions"),
    enabled: !!adopters.data?.items.some((a) => a.id === "vscode"),
  });

  const toggle = async (id: string, on: boolean) => {
    const o = org.data;
    if (!o) return;
    const next = on ? [...o.adopters.filter((a) => a !== id), id] : o.adopters.filter((a) => a !== id);
    try {
      await api.put("/organization", {
        company_name: o.company_name,
        legal_name: o.legal_name,
        domains: o.domains,
        country: o.country,
        industry: o.industry,
        contacts: o.contacts,
        adopters: next,
        checklist: { ...o.checklist, adopters: next.length > 0 },
      });
      await qc.invalidateQueries({ queryKey: ["organization"] });
      notifyOk(on ? "Added to your tools" : "Removed from your tools");
    } catch (e) {
      notifyError(e);
    }
  };

  const items = adopters.data?.items ?? [];
  const groups = [...new Set(items.map((a) => a.group))];
  const group = type ?? groups[0] ?? null;
  const inGroup = items.filter((a) => a.group === group);
  const item = inGroup.find((a) => a.id === toolId) ?? inGroup[0];
  return (
    <>
      <PageHeader
        title="Connect your tools"
        description="Choose how your people and systems will use AI through Captain. Each tool has downloads already set up for your company, a step-by-step install guide, and a short test to check it works."
      />
      <QueryState isLoading={adopters.isLoading || org.isLoading} error={adopters.error ?? org.error}>
        <Stack gap="xl">
          {adopters.data && (
            <Section title="Your Captain addresses" description="Downloads never contain a key. Each person or system uses its own Captain key (Captain keys page).">
              <Stack gap={10}>
                <AddressRow label="AI gateway" value={adopters.data.urls.gateway} />
                <AddressRow label="MCP tools" value={adopters.data.urls.mcp} />
              </Stack>
            </Section>
          )}
          {item && (
            <Paper withBorder p={20}>
              <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                <Select label="Type of tool" data={groups} value={group} onChange={(v) => { setType(v); setToolId(null); }} allowDeselect={false} />
                <Select
                  label="Tool"
                  data={inGroup.map((a) => ({ value: a.id, label: chosen.has(a.id) ? `${a.name} (in use)` : a.name }))}
                  value={item.id}
                  onChange={setToolId}
                  allowDeselect={false}
                />
              </SimpleGrid>
            </Paper>
          )}
          {item && (
            <Paper withBorder p={20}>
              <Group justify="space-between" align="flex-start" gap="sm">
                <Box miw={0}>
                  <Title order={3} fz={18} lh="26px">
                    {item.name}
                  </Title>
                  <Text size="sm" c={C.body} mt={4}>
                    {item.governs}
                  </Text>
                </Box>
                {item.calls_last_7_days > 0 ? (
                  <span title={item.channel_shared ? `Counts every ${item.channel} call: this channel is shared by several tools.` : undefined}>
                    <StatusBadge tone="good" icon={IconActivity} size="sm">
                      {item.channel_shared
                        ? `${item.calls_last_7_days.toLocaleString()} ${item.channel} uses, 7 days`
                        : `${item.calls_last_7_days.toLocaleString()} uses, 7 days`}
                    </StatusBadge>
                  </span>
                ) : (
                  <StatusBadge tone="neutral" size="sm">
                    No use yet
                  </StatusBadge>
                )}
              </Group>
              <Checkbox
                mt="sm"
                label="Our company uses this"
                checked={chosen.has(item.id)}
                disabled={!write}
                onChange={(e) => void toggle(item.id, e.currentTarget.checked)}
              />
              {item.id === "vscode" && editors.data && <EditorsLine data={editors.data} onOpen={() => setShowEditors(true)} />}
              <Box mt="lg">
                {/* Keyed by tool, so a pasted key is gone when another tool is chosen. */}
                <Guide key={item.id} item={item} />
              </Box>
            </Paper>
          )}
        </Stack>
      </QueryState>
      {editors.data && <EditorsModal data={editors.data} opened={showEditors} onClose={() => setShowEditors(false)} />}
    </>
  );
}

const newestFirst = (a: string, b: string) => b.localeCompare(a, undefined, { numeric: true });

function EditorsLine({ data, onOpen }: { data: EditorReports; onOpen: () => void }) {
  const n = data.items.length;
  if (n === 0) {
    return (
      <Text size="sm" c="dimmed" mt="xs">
        No editor has reported the Captain extension in the last {data.days} days.
      </Text>
    );
  }
  const versions = Object.entries(data.versions)
    .sort(([a], [b]) => newestFirst(a, b))
    .map(([v, count]) => `${v} on ${count}`)
    .join(", ");
  return (
    <Group gap="xs" mt="xs" wrap="wrap">
      <Text size="sm" c={C.body}>
        Captain extension on {n} {n === 1 ? "computer" : "computers"}: version {versions}.
      </Text>
      {data.with_problems > 0 && (
        <StatusBadge tone="warn" icon={IconAlertTriangle} size="sm">
          {data.with_problems} {data.with_problems === 1 ? "needs" : "need"} attention
        </StatusBadge>
      )}
      <Button size="compact-xs" variant="subtle" onClick={onOpen}>
        Show editors
      </Button>
    </Group>
  );
}

function EditorsModal({ data, opened, onClose }: { data: EditorReports; opened: boolean; onClose: () => void }) {
  const newest = Object.keys(data.versions).sort(newestFirst)[0];
  return (
    <Modal opened={opened} onClose={onClose} title="Editors with the Captain extension" size="xl">
      <Text size="sm" c="dimmed" mb="sm">
        The latest daily report from each person's editor on each computer, in the last {data.days} days. Reports say which versions run and
        whether the setup has a problem. They never include folder names, files or keys.
      </Text>
      <Table withTableBorder>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Who</Table.Th>
            <Table.Th>Editor</Table.Th>
            <Table.Th>Extension</Table.Th>
            <Table.Th>Last report</Table.Th>
            <Table.Th>Setup</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {data.items.map((i, k) => (
            <Table.Tr key={k}>
              <Table.Td>{i.who}</Table.Td>
              <Table.Td>{[i.editor, i.editor_version].filter(Boolean).join(" ")}</Table.Td>
              <Table.Td>
                {i.extension_version ?? "—"}
                {i.extension_version && newest && i.extension_version !== newest && (
                  <Text span size="xs" c="dimmed">
                    {" "}
                    (older)
                  </Text>
                )}
              </Table.Td>
              <Table.Td title={when(i.last_report)}>{ago(i.last_report)}</Table.Td>
              <Table.Td>
                {i.problems.length ? (
                  <Stack gap={4}>
                    {i.problems.map((p) => (
                      <Text key={p} size="sm">
                        {p}
                      </Text>
                    ))}
                  </Stack>
                ) : (
                  "Set up correctly"
                )}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Modal>
  );
}

function AddressRow({ label, value }: { label: string; value: string }) {
  return (
    <Group gap="sm" wrap="wrap" style={{ rowGap: 4 }}>
      <Text size="sm" fw={500} c={C.body} w={{ base: "100%", xs: 110 }}>
        {label}
      </Text>
      <Group gap="sm" wrap="nowrap" miw={0}>
        <Code style={{ wordBreak: "break-all" }}>{value}</Code>
        <CopyButton value={value}>
          {({ copied, copy }) => (
            <Button size="compact-xs" variant="subtle" leftSection={copied ? <IconCheck size={12} /> : <IconCopy size={12} />} onClick={copy}>
              {copied ? "Copied" : "Copy"}
            </Button>
          )}
        </CopyButton>
      </Group>
    </Group>
  );
}

// The downloads that need the person's own values put into them.
const CHAT_FILE = "vscode-copilot-model";
const KEY_FILES = [CHAT_FILE, "mcp-antigravity"];

interface ChatProvider {
  apiKey: string;
  models: { id: string }[];
}

/** The short narrated video for a guide. Shown only when there is one. */
function GuideVideo({ guide }: { guide: string }) {
  const inEditor = guide === "vscode";
  const q = useQuery({ queryKey: ["guide-video", guide], queryFn: () => getBlobUrl(`/guides/${guide}/video`), retry: false, staleTime: Infinity });
  useEffect(() => () => void (q.data && URL.revokeObjectURL(q.data)), [q.data]);
  // The thumbnail is optional: without it the video simply shows its first frame.
  const poster = useQuery({ queryKey: ["guide-poster", guide], queryFn: () => getBlobUrl(`/guides/${guide}/poster`), retry: false, staleTime: Infinity });
  useEffect(() => () => void (poster.data && URL.revokeObjectURL(poster.data)), [poster.data]);
  if (q.isLoading || poster.isLoading) return <Loader size="sm" />;
  if (!q.data) return null;
  return (
    <Paper withBorder p="md">
      <Text fw={600} size="sm" mb={6}>
        Watch the steps (about 2 minutes)
      </Text>
      {/* eslint-disable-next-line jsx-a11y/media-has-caption -- the steps are written out below */}
      <video src={q.data} poster={poster.data} controls preload="metadata" style={{ width: "100%", maxWidth: 720, borderRadius: 8, background: "#141b34" }} aria-label="Install video" />
      <Text fz={12} c="dimmed" mt={6}>
        {inEditor
          ? "A recording of these steps in the Captain console and in VS Code, with a voice-over."
          : "A recording of the Captain console doing these steps, with a voice-over. What happens inside your own app is in the written steps below."}
      </Text>
    </Paper>
  );
}

/** The files to download, with the person's key and models already in them, above the steps.
 * The key stays in this browser window: it is written into the file here and never sent. */
function Guide({ item }: { item: AdopterItem }) {
  const q = useQuery({ queryKey: ["guide", item.guide], queryFn: () => getText(`/guides/${item.guide}`) });
  const hasChat = item.downloads.some((d) => d.id === CHAT_FILE);
  const chat = useQuery({
    queryKey: ["chat-file"],
    queryFn: async () => JSON.parse(await getText(`/downloads/${CHAT_FILE}`)) as ChatProvider[],
    enabled: hasChat,
  });
  const [key, setKey] = useState("");
  const [picked, setPicked] = useState<string[] | null>(null);
  const all = chat.data?.[0]?.models.map((m) => m.id).filter((id) => id !== "<model name>") ?? [];
  const models = picked ?? all;

  // Nothing downloads until the person has given what goes into the files.
  const needsKey = item.downloads.some((d) => KEY_FILES.includes(d.id));
  const missing = [needsKey && !key.trim() ? "your Captain key" : "", hasChat && models.length === 0 ? "at least one model" : ""].filter(Boolean);
  const locked = missing.length > 0;

  const get = async (d: DownloadItem) => {
    if (!KEY_FILES.includes(d.id)) return download(`/downloads/${d.id}`, d.filename);
    const file = JSON.parse(await getText(`/downloads/${d.id}`));
    const secret = key.trim();
    if (d.id === CHAT_FILE) {
      const provider = (file as ChatProvider[])[0]!;
      if (models.length) provider.models = provider.models.filter((m) => models.includes(m.id));
      if (secret) provider.apiKey = secret;
    } else if (secret) {
      file.mcpServers.captain.headers.Authorization = `Bearer ${secret}`;
    }
    saveFile(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }), d.filename);
  };

  return (
    <Stack>
      {item.downloads.length > 0 && (
        <Paper withBorder p={16}>
          <Stack gap="sm">
            <Text fw={600} c={C.heading}>
              Your files
            </Text>
            {item.downloads.some((d) => KEY_FILES.includes(d.id)) && (
              <PasswordInput
                label="Your Captain key"
                description="Written into the settings file here in your browser. It is not sent or saved anywhere."
                placeholder="Paste the key"
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.currentTarget.value)}
              />
            )}
            {hasChat && all.length > 0 && (
              <MultiSelect label="Models to put in the settings file" data={all} value={models} onChange={setPicked} />
            )}
            {hasChat && chat.data && all.length === 0 && (
              <Alert color="yellow">No model is set up yet. Add one on Models &amp; tools and pick it in an AI use.</Alert>
            )}
            {locked && <Text fz={12} c="dimmed">Downloads unlock when you enter {missing.join(" and ")}.</Text>}
            {item.downloads.map((d) => (
              <Group key={d.id} justify="space-between" wrap="nowrap" gap="sm">
                <Box miw={0}>
                  <Text size="sm" c={C.heading}>
                    {d.label}
                  </Text>
                  <Text fz={12} c="dimmed">
                    {d.filename}
                  </Text>
                </Box>
                <Button
                  size="xs"
                  variant="default"
                  style={{ flexShrink: 0 }}
                  leftSection={<IconDownload size={14} />}
                  aria-label={`Download ${d.filename}`}
                  disabled={locked}
                  onClick={() => get(d).catch(notifyError)}
                >
                  Download
                </Button>
              </Group>
            ))}
          </Stack>
        </Paper>
      )}
      <GuideVideo guide={item.guide} />
      {q.isLoading ? <Loader /> : q.error ? <Alert color="red">This guide could not be loaded.</Alert> : <Markdown text={q.data ?? ""} />}
    </Stack>
  );
}

// A small renderer for the guides (headings, lists, tables, code blocks, bold, code, links).
function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith("**")) parts.push(<b key={m.index}>{t.slice(2, -2)}</b>);
    else if (t.startsWith("`")) parts.push(<Code key={m.index}>{t.slice(1, -1)}</Code>);
    else parts.push(<Fragment key={m.index}>{t.slice(1, t.indexOf("]"))}</Fragment>);
    last = m.index + t.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const at = (k: number): string => lines[k] ?? "";
  const isItem = (l: string) => /^\s*(\d+\.|-) /.test(l);
  const isFence = (l: string) => l.trim().startsWith("```");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = at(i);
    if (isFence(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !isFence(at(i))) body.push(at(i++).replace(/^ {3}/, ""));
      i++;
      const code = body.join("\n");
      out.push(
        <div key={i} style={{ position: "relative" }}>
          <Code block>{code}</Code>
          <CopyButton value={code}>
            {({ copied, copy }) => (
              <Button size="compact-xs" variant="default" leftSection={copied ? <IconCheck size={12} /> : <IconCopy size={12} />} onClick={copy} style={{ position: "absolute", top: 6, right: 6 }}>
                {copied ? "Copied" : "Copy"}
              </Button>
            )}
          </CopyButton>
        </div>,
      );
      continue;
    }
    if (/^#{1,3} /.test(line)) {
      const level = line.indexOf(" ");
      out.push(
        <Title key={i} order={(level + 1) as 2 | 3 | 4} mt={level === 1 ? 0 : "md"}>
          {inline(line.slice(level + 1))}
        </Title>,
      );
      i++;
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && at(i).startsWith("|")) {
        const cells = at(i)
          .split("|")
          .slice(1, -1)
          .map((c) => c.trim());
        if (!cells.every((c) => /^-+$/.test(c))) rows.push(cells);
        i++;
      }
      const [head = [], ...body] = rows;
      out.push(
        <Table key={i} withTableBorder>
          <Table.Thead>
            <Table.Tr>
              {head.map((c, k) => (
                <Table.Th key={k}>{inline(c)}</Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {body.map((r, k) => (
              <Table.Tr key={k}>
                {r.map((c, j) => (
                  <Table.Td key={j}>{inline(c)}</Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>,
      );
      continue;
    }
    if (isItem(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items: ReactNode[] = [];
      while (i < lines.length && isItem(at(i))) {
        const raw = at(i).replace(/^\s*(\d+\.|-) /, "");
        const sub: string[] = [];
        i++;
        // Indented lines belong to this step; an indented code block ends it (rendered after).
        while (i < lines.length && /^\s{2,}\S/.test(at(i)) && !isFence(at(i))) sub.push(at(i++).trim().replace(/^- /, "• "));
        items.push(
          <List.Item key={items.length}>
            {inline(raw)}
            {sub.map((t, k) => (
              <Text key={k} size="sm">
                {inline(t)}
              </Text>
            ))}
          </List.Item>,
        );
      }
      out.push(
        <List key={i} type={ordered ? "ordered" : "unordered"} spacing={4} withPadding>
          {items}
        </List>,
      );
      continue;
    }
    if (line.trim()) out.push(<Text key={i}>{inline(line)}</Text>);
    i++;
  }
  return <Stack gap="sm">{out}</Stack>;
}
