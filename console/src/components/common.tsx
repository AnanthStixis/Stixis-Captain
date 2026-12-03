import { Alert, Box, Button, Center, Group, Loader, Modal, Stack, Text, TextInput, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertTriangle, IconCircleFilled, IconLock } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";

import { ApiError } from "../api";
import { C } from "../theme";
import { DECISIONS, KpiCard, StatusBadge } from "./ui";

/** The top of every page: title, a short description and the page's actions. */
export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <Group justify="space-between" align="flex-end" mb="lg" wrap="wrap" gap="md">
      <Box miw={0} style={{ flex: "1 1 320px" }}>
        <Title order={2} style={{ letterSpacing: "-0.01em" }}>
          {title}
        </Title>
        {description && (
          <Text c="dimmed" maw={760} mt={4}>
            {description}
          </Text>
        )}
      </Box>
      {actions && (
        <Group gap="xs" wrap="wrap">
          {actions}
        </Group>
      )}
    </Group>
  );
}

/** Loading and error states for any query. Inside a card that runs edge to edge (`flush`),
 * the error keeps the card's padding (styles.css). */
export function QueryState({ isLoading, error, children }: { isLoading: boolean; error: unknown; children: ReactNode }) {
  if (isLoading)
    return (
      <Center py="xl">
        <Loader aria-label="Loading" size="sm" />
      </Center>
    );
  if (error) {
    const e = error as ApiError;
    if (e.status === 403)
      return (
        <Alert className="cp-query-alert" icon={<IconLock size={18} />} color="gray" title="Not available for your role">
          {e.message}
        </Alert>
      );
    return (
      <Alert className="cp-query-alert" icon={<IconAlertTriangle size={18} />} color="red" title="Could not load">
        {e.message ?? String(error)}
      </Alert>
    );
  }
  return <>{children}</>;
}

/** A key figure without a trend (pages that show totals only). */
export function StatCard({ label, value, hint, color }: { label: string; value: ReactNode; hint?: string; color?: string }) {
  const tones: Record<string, string> = { red: "#B42318", yellow: "#8A5A00", orange: "#9C3B00", teal: "#0A6650", green: "#006C10" };
  return <KpiCard label={label} value={value} note={hint} valueColor={color ? (tones[color] ?? color) : undefined} />;
}

export function DecisionBadge({ value }: { value: string | null | undefined }) {
  if (!value) return <Text c="dimmed">—</Text>;
  const d = DECISIONS[value];
  if (!d) return <StatusBadge tone="neutral">{value.replaceAll("_", " ").toLowerCase()}</StatusBadge>;
  return (
    <StatusBadge tone={d.tone} icon={d.icon}>
      {d.label}
    </StatusBadge>
  );
}

const RISK: Record<string, { label: string; tone: "good" | "warn" | "serious" | "crit" }> = {
  LOW: { label: "Low", tone: "good" },
  MEDIUM: { label: "Medium", tone: "warn" },
  HIGH: { label: "High", tone: "serious" },
  CRITICAL: { label: "Critical", tone: "crit" },
};

export function RiskBadge({ value }: { value: string | null | undefined }) {
  if (!value) return <Text c="dimmed">—</Text>;
  const r = RISK[value] ?? { label: value, tone: "warn" as const };
  return (
    <StatusBadge tone={r.tone} icon={IconCircleFilled}>
      {r.label}
    </StatusBadge>
  );
}

const TIER: Record<string, { label: string; tone: "neutral" | "warn" | "serious" | "crit" }> = {
  TIER_1: { label: "Critical", tone: "crit" },
  TIER_2: { label: "High", tone: "serious" },
  TIER_3: { label: "Medium", tone: "warn" },
  TIER_4: { label: "Low", tone: "neutral" },
};

/** An AI Register risk level (Tier 1 is the most critical), in plain words. */
export function TierBadge({ value }: { value: string }) {
  const t = TIER[value] ?? { label: value, tone: "neutral" as const };
  return (
    <StatusBadge tone={t.tone} icon={IconCircleFilled} size="sm">
      {t.label}
    </StatusBadge>
  );
}

export function notifyError(e: unknown): void {
  const err = e as ApiError;
  notifications.show({ color: "red", title: err.code ?? "Error", message: err.message ?? String(e) });
}

export function notifyOk(message: string): void {
  notifications.show({ color: "teal", title: "Done", message });
}

/** Confirmation for actions that change controls; a reason is required and audited. */
export function ReasonModal({ opened, title, description, confirmLabel, danger, onClose, onConfirm }: {
  opened: boolean;
  title: string;
  description: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  onClose: () => void;
  onConfirm: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Modal opened={opened} onClose={onClose} title={title} centered>
      <Stack>
        <Box fz="sm" c={C.body}>
          {description}
        </Box>
        <TextInput
          label="Reason (recorded in the evidence ledger)"
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          data-autofocus
          required
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            color={danger ? "red" : undefined}
            loading={busy}
            disabled={reason.trim().length < 3}
            onClick={async () => {
              setBusy(true);
              try {
                await onConfirm(reason.trim());
                setReason("");
                onClose();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            {confirmLabel}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
