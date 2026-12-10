import { Alert, Box, Button, Checkbox, Code, Group, List, Loader, Modal, Paper, SimpleGrid, Stack, Table, Text, Title } from "@mantine/core";
import { CopyButton } from "../components/CopyButton";
import { IconActivity, IconAlertTriangle, IconBook, IconCheck, IconCopy, IconDownload } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState, type ReactNode } from "react";

import { api, download, getText, type Organization } from "../api";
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
  const [guide, setGuide] = useState<AdopterItem | null>(null);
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

  const groups = [...new Set(adopters.data?.items.map((a) => a.group) ?? [])];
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
          {groups.map((g) => (
            <Box key={g} component="section" aria-label={g}>
              <Text className="cp-overline" mb={10}>
                {g}
              </Text>
              <SimpleGrid cols={{ base: 1, md: 2 }} spacing={20}>
                {adopters.data?.items
                  .filter((a) => a.group === g)
                  .map((a) => (
                    <Paper key={a.id} withBorder p={20} style={{ display: "flex", flexDirection: "column" }}>
                      <Group justify="space-between" align="flex-start" wrap="nowrap" gap="sm">
                        <Checkbox
                          label={
                            <Text fw={600} c={C.heading}>
                              {a.name}
                            </Text>
                          }
                          description={chosen.has(a.id) ? "Your company uses this" : "Tick if your company uses this"}
                          checked={chosen.has(a.id)}
                          disabled={!write}
                          onChange={(e) => void toggle(a.id, e.currentTarget.checked)}
                        />
                        {a.calls_last_7_days > 0 ? (
                          <span title={a.channel_shared ? `Counts every ${a.channel} call: this channel is shared by several tools.` : undefined}>
                            <StatusBadge tone="good" icon={IconActivity} size="sm">
                              {a.channel_shared
                                ? `${a.calls_last_7_days.toLocaleString()} ${a.channel} uses, 7 days`
                                : `${a.calls_last_7_days.toLocaleString()} uses, 7 days`}
                            </StatusBadge>
                          </span>
                        ) : (
                          <StatusBadge tone="neutral" size="sm">
                            No use yet
                          </StatusBadge>
                        )}
                      </Group>
                      <Text size="sm" c={C.body} mt="sm">
                        {a.governs}
                      </Text>
                      {a.id === "vscode" && editors.data && <EditorsLine data={editors.data} onOpen={() => setShowEditors(true)} />}
                      {a.downloads.length > 0 && (
                        <Box mt="md" style={{ border: `1px solid ${C.lineSoft}`, borderRadius: 10 }}>
                          {a.downloads.map((d, n) => (
                            <Group
                              key={d.id}
                              justify="space-between"
                              wrap="nowrap"
                              gap="sm"
                              px={12}
                              py={10}
                              style={n ? { borderTop: `1px solid ${C.lineSoft}` } : undefined}
                            >
                              <Box miw={0}>
                                <Text size="sm" c={C.heading}>
                                  {d.label}
                                </Text>
                                {d.note && (
                                  <Text fz={12} c="dimmed">
                                    {d.note}
                                  </Text>
                                )}
                              </Box>
                              <Button
                                size="xs"
                                variant="default"
                                style={{ flexShrink: 0 }}
                                leftSection={<IconDownload size={14} />}
                                onClick={() => download(`/downloads/${d.id}`, d.filename).catch(notifyError)}
                              >
                                Download
                              </Button>
                            </Group>
                          ))}
                        </Box>
                      )}
                      <Box mt="auto" pt="md">
                        <Button variant="default" leftSection={<IconBook size={16} />} onClick={() => setGuide(a)}>
                          Install and test guide
                        </Button>
                      </Box>
                    </Paper>
                  ))}
              </SimpleGrid>
            </Box>
          ))}
        </Stack>
      </QueryState>
      <GuideModal item={guide} onClose={() => setGuide(null)} />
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

function GuideModal({ item, onClose }: { item: AdopterItem | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ["guide", item?.guide], queryFn: () => getText(`/guides/${item!.guide}`), enabled: !!item });
  return (
    <Modal opened={!!item} onClose={onClose} title={item?.name} size="xl">
      {q.isLoading ? <Loader /> : q.error ? <Alert color="red">This guide could not be loaded.</Alert> : <Markdown text={q.data ?? ""} />}
    </Modal>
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
