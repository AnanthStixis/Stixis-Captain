import { ActionIcon, Alert, Box, Button, Group, Menu, Modal, PasswordInput, ScrollArea, Select, Stack, Table, Text, TextInput, Tooltip, VisuallyHidden } from "@mantine/core";
import {
  IconCircleCheck,
  IconCircleDashed,
  IconDots,
  IconKey,
  IconListCheck,
  IconPlugConnected,
  IconPlus,
  IconRefresh,
  IconServer,
  IconTrash,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../api";
import { can, useMe } from "../App";
import { notifyError, notifyOk, PageHeader, QueryState } from "../components/common";
import { ProviderModelsModal } from "../components/ProviderModels";
import { SafeDeleteModal } from "../components/SafeDelete";
import { Code, EmptyState, IconTile, Section, StatusBadge, useNewFromAddress } from "../components/ui";
import { ago, when } from "../format";
import { C } from "../theme";

interface StoredKey {
  id: string;
  last4: string;
  created_by: string;
  created_at: string;
}

interface ProviderRow {
  provider_id: string;
  kind: string;
  base_url: string | null;
  active: boolean;
  key: StoredKey | null;
  key_source: "captain" | "server" | "none";
}

interface AiKeysResponse {
  enabled: boolean;
  items: ProviderRow[];
  kinds: string[];
}

const KIND_LABEL: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Google Gemini",
  azure_openai: "Azure OpenAI",
  mistral: "Mistral",
  cohere: "Cohere",
  self_hosted: "Self-hosted (OpenAI-compatible)",
};
const NEEDS_URL = new Set(["azure_openai", "self_hosted", "cohere"]);

export function AiKeysPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const write = can(me, "aikeys:write");
  const q = useQuery({ queryKey: ["ai-keys"], queryFn: () => api.get<AiKeysResponse>("/ai-keys") });
  const [editing, setEditing] = useState<{ provider_id: string; kind: string; base_url: string } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [picking, setPicking] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["ai-keys"] });
  const canEdit = write && !!q.data?.enabled;
  const items = q.data?.items ?? [];
  const addNew = () => setEditing({ provider_id: "", kind: "openai", base_url: "" });
  // The form waits until the page knows whether this install stores AI keys at all.
  useNewFromAddress(addNew, q.data ? canEdit : undefined);

  const test = async (id: string) => {
    setTesting(id);
    try {
      const r = await api.post<{ ok: boolean; message: string }>(`/ai-keys/${encodeURIComponent(id)}/test`);
      if (r.ok) notifyOk(r.message);
      else notifyError(new Error(r.message));
    } catch (e) {
      notifyError(e);
    } finally {
      setTesting(null);
    }
  };

  return (
    <>
      <PageHeader
        title="AI keys"
        description="Your company's keys for AI providers such as OpenAI or Anthropic. People never get these keys: they use their own Captain key, and Captain uses this key on their behalf. A key is stored encrypted and is never shown again after you save it."
        actions={
          canEdit && (
            <Button leftSection={<IconPlus size={16} />} onClick={addNew}>
              Add an AI key
            </Button>
          )
        }
      />
      <Stack gap="lg">
        {q.data && !q.data.enabled && (
          <Alert color="yellow" icon={<IconServer size={18} />} title="Keys are managed on the server for this install">
            Storing AI keys from this page is switched off (the install has no CAPTAIN_SECRETS_KEY). Your platform team manages provider keys in the server's vault instead.
          </Alert>
        )}
        <Section
          flush
          title="AI providers"
          description={q.data ? `${items.length} ${items.length === 1 ? "provider" : "providers"}, ${items.filter((p) => p.active).length} in use` : undefined}
        >
          <QueryState isLoading={q.isLoading} error={q.error}>
            {items.length === 0 ? (
              <EmptyState
                title="No AI providers yet"
                icon={IconKey}
                action={
                  canEdit && (
                    <Button leftSection={<IconPlus size={16} />} onClick={addNew}>
                      Add an AI key
                    </Button>
                  )
                }
              >
                Add your company's key for OpenAI, Anthropic or another provider. Captain uses it on everyone's behalf.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={860}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Provider</Table.Th>
                      <Table.Th>Key</Table.Th>
                      <Table.Th>Added</Table.Th>
                      <Table.Th>Status</Table.Th>
                      {canEdit && (
                        <Table.Th w={150}>
                          <VisuallyHidden>Actions</VisuallyHidden>
                        </Table.Th>
                      )}
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {items.map((p) => (
                      <Table.Tr key={p.provider_id}>
                        <Table.Td maw={360}>
                          <Group gap={12} wrap="nowrap">
                            <IconTile icon={IconKey} />
                            <Box miw={0}>
                              <Text size="sm" fw={500} c={C.heading} truncate>
                                {p.provider_id}
                              </Text>
                              <Text fz={12} c="dimmed" truncate>
                                {KIND_LABEL[p.kind] ?? p.kind}
                                {p.base_url ? ` · ${p.base_url}` : ""}
                              </Text>
                            </Box>
                          </Group>
                        </Table.Td>
                        <Table.Td>
                          {p.key_source === "captain" && p.key ? (
                            <Code>…{p.key.last4}</Code>
                          ) : p.key_source === "server" ? (
                            <Text span size="sm" c="dimmed">
                              Kept in the server's vault
                            </Text>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              No key
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {p.key ? (
                            <Tooltip label={when(p.key.created_at)}>
                              <Text span size="sm" c={C.secondary}>
                                {ago(p.key.created_at)} by {p.key.created_by}
                              </Text>
                            </Tooltip>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              —
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {p.active ? (
                            <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
                              In use
                            </StatusBadge>
                          ) : (
                            <StatusBadge tone="neutral" icon={IconCircleDashed} size="sm">
                              Switched off
                            </StatusBadge>
                          )}
                        </Table.Td>
                        {canEdit && (
                          <Table.Td>
                            <Group gap={6} justify="flex-end" wrap="nowrap">
                              {p.key_source === "captain" && (
                                <Button
                                  size="xs"
                                  variant="default"
                                  leftSection={<IconPlugConnected size={14} />}
                                  loading={testing === p.provider_id}
                                  onClick={() => void test(p.provider_id)}
                                >
                                  Test
                                </Button>
                              )}
                              <Menu position="bottom-end" width={200}>
                                <Menu.Target>
                                  <ActionIcon variant="subtle" color="gray" aria-label={`Actions for ${p.provider_id}`}>
                                    <IconDots size={18} />
                                  </ActionIcon>
                                </Menu.Target>
                                <Menu.Dropdown>
                                  {p.key_source === "captain" && (
                                    <Menu.Item leftSection={<IconListCheck size={16} />} onClick={() => setPicking(p.provider_id)}>
                                      Choose models
                                    </Menu.Item>
                                  )}
                                  <Menu.Item
                                    leftSection={p.key_source === "captain" ? <IconRefresh size={16} /> : <IconPlus size={16} />}
                                    onClick={() => setEditing({ provider_id: p.provider_id, kind: p.kind, base_url: p.base_url ?? "" })}
                                  >
                                    {p.key_source === "captain" ? "Replace key" : "Add key"}
                                  </Menu.Item>
                                  {p.key_source === "captain" && (
                                    <>
                                      <Menu.Divider />
                                      <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={() => setDeleting(p.provider_id)}>
                                        Delete
                                      </Menu.Item>
                                    </>
                                  )}
                                </Menu.Dropdown>
                              </Menu>
                            </Group>
                          </Table.Td>
                        )}
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Section>
      </Stack>
      {editing && (
        <KeyModal
          initial={editing}
          kinds={q.data?.kinds ?? []}
          onClose={() => setEditing(null)}
          onSaved={async (id) => {
            setEditing(null);
            await refresh();
            setPicking(id);
          }}
        />
      )}
      {picking && <ProviderModelsModal providerId={picking} onClose={() => setPicking(null)} />}
      {deleting && (
        <SafeDeleteModal
          what={`the AI key ${deleting}`}
          checkPath={`/ai-keys/${encodeURIComponent(deleting)}/delete-check`}
          deletePath={`/ai-keys/${encodeURIComponent(deleting)}`}
          onClose={() => setDeleting(null)}
          onDeleted={refresh}
        />
      )}
    </>
  );
}

export function KeyModal({ initial, kinds, onClose, onSaved }: { initial: { provider_id: string; kind: string; base_url: string }; kinds: string[]; onClose: () => void; onSaved: (providerId: string) => Promise<void> }) {
  const isNew = !initial.provider_id;
  const [f, setF] = useState({ ...initial, key: "" });
  const [busy, setBusy] = useState(false);
  const needsUrl = NEEDS_URL.has(f.kind);
  const ready = f.provider_id.trim().length >= 2 && f.key.trim().length >= 8 && (!needsUrl || f.base_url.trim());
  return (
    <Modal opened onClose={onClose} title={isNew ? "Add an AI key" : `New key for ${initial.provider_id}`} centered>
      <Stack>
        <Select label="AI provider" data={kinds.map((k) => ({ value: k, label: KIND_LABEL[k] ?? k }))} value={f.kind} onChange={(v) => setF({ ...f, kind: v ?? "openai" })} disabled={!isNew} allowDeselect={false} />
        <TextInput
          label="Name"
          description="A short name for this provider in Captain, for example openai-main."
          value={f.provider_id}
          onChange={(e) => setF({ ...f, provider_id: e.currentTarget.value })}
          disabled={!isNew}
          required
        />
        {(needsUrl || !isNew) && (
          <TextInput
            label="Address (base URL)"
            description={needsUrl ? "Required for this provider, for example your Azure OpenAI endpoint." : "Leave as it is unless your provider gave you a different address."}
            value={f.base_url}
            onChange={(e) => setF({ ...f, base_url: e.currentTarget.value })}
            required={needsUrl}
          />
        )}
        <PasswordInput
          label="API key"
          description="Paste the key from your provider's website. It is encrypted when saved and never shown again."
          value={f.key}
          onChange={(e) => setF({ ...f, key: e.currentTarget.value })}
          autoComplete="off"
          required
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={!ready}
            onClick={async () => {
              setBusy(true);
              try {
                await api.post("/ai-keys", { provider_id: f.provider_id.trim(), kind: f.kind, key: f.key.trim(), base_url: f.base_url.trim() || null });
                notifyOk("The provider accepted the key; it is saved.");
                await onSaved(f.provider_id.trim());
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Save key
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
