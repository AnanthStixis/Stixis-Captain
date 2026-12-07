import { Box, Button, Stack, Text } from "@mantine/core";
import { IconCheck } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type RegisterEntry } from "../api";
import { KeyModal } from "../pages/AiKeys";
import { BudgetModal } from "../pages/Budgets";
import { EntryModal } from "../pages/Register";
import { AddModel, SetPrice } from "../pages/Registry";
import { C, TONES } from "../theme";
import { StatusBadge } from "./ui";

export interface Step {
  key: string;
  label: string;
  done: boolean;
  detail: string;
  missing?: string[];
}
export interface Readiness {
  steps: Step[];
  ready_for_keys: boolean;
}

export function useReadiness() {
  return useQuery({
    queryKey: ["readiness"],
    queryFn: () => api.get<Readiness>("/readiness"),
  });
}

/** The steps a company needs before its first AI call. Each one is checked live and its
 * form opens right here, so the org admin never has to hunt through the menu. */
export function SetupSteps({
  upTo,
  onKeyStep,
}: {
  upTo?: string;
  onKeyStep?: () => void;
}) {
  const qc = useQueryClient();
  const q = useReadiness();
  const reg = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
  });
  const kinds = useQuery({
    queryKey: ["ai-keys"],
    queryFn: () => api.get<{ kinds: string[] }>("/ai-keys"),
  });
  const [open, setOpen] = useState<string | null>(null);
  const refresh = async () => {
    for (const k of [
      "readiness",
      "register",
      "registry",
      "prices",
      "budgets",
      "ai-keys",
      "keys",
    ])
      await qc.invalidateQueries({ queryKey: [k] });
  };
  const close = () => {
    setOpen(null);
    void refresh();
  };
  if (!q.data) return null;
  const all = q.data.steps;
  const steps = upTo
    ? all.slice(0, all.findIndex((s) => s.key === upTo) + 1 || all.length)
    : all;
  const next = steps.find((s) => !s.done)?.key;
  const price = all.find((s) => s.key === "price");
  return (
    <Stack gap={0}>
      <Box style={{ border: `1px solid ${C.line}`, borderRadius: 12, overflow: "hidden" }}>
        {steps.map((s, i) => {
          const current = s.key === next;
          return (
            <Box
              key={s.key}
              className="cp-row"
              style={{
                alignItems: "center",
                padding: "12px 16px",
                ...(i === 0 ? { borderTop: 0 } : {}),
                ...(current ? { background: "#F7F8FF" } : {}),
              }}
            >
              <Box
                aria-hidden
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flex: "none",
                  width: 28,
                  height: 28,
                  borderRadius: "50%",
                  fontSize: 12,
                  fontWeight: 600,
                  background: s.done ? TONES.good.fill : "#fff",
                  color: s.done ? "#fff" : current ? C.accent : C.muted,
                  border: s.done ? 0 : `2px solid ${current ? C.accent : C.line}`,
                }}
              >
                {s.done ? <IconCheck size={15} stroke={2.5} /> : i + 1}
              </Box>
              <Box style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm" fw={current ? 600 : 500} c={s.done ? C.secondary : C.heading}>
                  {s.label}
                </Text>
                <Text fz={12} c="dimmed">
                  {s.detail}
                </Text>
              </Box>
              {s.done ? (
                <StatusBadge tone="good" size="sm">
                  Done
                </StatusBadge>
              ) : (
                <Button
                  size="xs"
                  variant={current ? "filled" : "default"}
                  style={{ flex: "none" }}
                  onClick={() =>
                    s.key === "captain_key" && onKeyStep
                      ? onKeyStep()
                      : setOpen(s.key)
                  }
                >
                  {current ? "Do it now" : "Open"}
                </Button>
              )}
            </Box>
          );
        })}
      </Box>
      {open === "ai_key" && (
        <KeyModal
          initial={{ provider_id: "", kind: "openai", base_url: "" }}
          kinds={kinds.data?.kinds ?? ["openai"]}
          onClose={close}
          onSaved={async () => close()}
        />
      )}
      {open === "ai_use" && (
        <EntryModal
          entry={null}
          taken={(reg.data ?? []).map((r) => r.id)}
          onClose={close}
        />
      )}
      {open === "model" && <AddModel onClose={close} />}
      {open === "price" && price?.missing?.[0] && (
        <SetPrice alias={price.missing[0]} onClose={close} />
      )}
      {open === "price" && !price?.missing?.length && (
        <AddModel onClose={close} />
      )}
      {open === "budget" && (
        <BudgetModal opened onClose={close} onSaved={() => void refresh()} />
      )}
    </Stack>
  );
}
