import { Alert, Button, Card, Group, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconCircleCheck, IconDeviceLaptop } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api";

interface Preview {
  app: string;
  label: string;
  person: string;
}

const APP_NAMES: Record<string, string> = { codex: "Codex Desktop", claude: "Claude Desktop" };

/**
 * An employee's computer shows a short code while it connects an AI app to Captain. The
 * employee signs in as usual, checks the code is the one on their screen and approves it:
 * their OWN Captain key is then sent to that computer. Nothing is copied or typed besides the code.
 */
export function EnrollPage() {
  const [params] = useSearchParams();
  const [code, setCode] = useState((params.get("code") ?? "").toUpperCase());
  const [asked, setAsked] = useState((params.get("code") ?? "").toUpperCase());
  const [outcome, setOutcome] = useState<"approved" | "denied" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const preview = useQuery({
    queryKey: ["enroll-preview", asked],
    queryFn: () => api.get<Preview>(`/desktop/enroll/preview?code=${encodeURIComponent(asked)}`),
    enabled: asked.length >= 8 && outcome === null,
    retry: false,
  });

  const act = async (what: "approve" | "deny") => {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/desktop/enroll/${what}`, { code: asked });
      setOutcome(what === "approve" ? "approved" : "denied");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const appName = preview.data ? (APP_NAMES[preview.data.app] ?? preview.data.app) : "";
  return (
    <Stack maw={520} mx="auto" mt="xl" gap="md">
      <Group gap="xs">
        <IconDeviceLaptop size={28} />
        <Title order={2}>Connect an AI app on your computer</Title>
      </Group>
      {outcome === "approved" ? (
        <Alert color="green" icon={<IconCircleCheck />} title="Approved">
          Your computer is being connected. You can close this page and keep working; nothing else
          is needed.
        </Alert>
      ) : outcome === "denied" ? (
        <Alert color="gray" title="Cancelled">
          Nothing was connected. If this was not you, tell your administrator.
        </Alert>
      ) : (
        <Card withBorder>
          <Stack gap="sm">
            <Text size="sm">
              Enter the code shown on your computer. Only approve a code you started yourself.
            </Text>
            <Group align="flex-end">
              <TextInput
                label="Code on your screen"
                placeholder="ABCD-2345"
                value={code}
                onChange={(e) => setCode(e.currentTarget.value.toUpperCase())}
                maxLength={9}
                style={{ flex: 1 }}
              />
              <Button variant="default" onClick={() => setAsked(code)} disabled={code.length < 8}>
                Check
              </Button>
            </Group>
            {preview.isError && (
              <Alert color="red">
                {preview.error instanceof ApiError
                  ? preview.error.message
                  : "That code could not be checked."}
              </Alert>
            )}
            {preview.data && (
              <Alert color="blue" title={`${appName} on ${preview.data.label || "a computer"}`}>
                Approving connects it to Captain as <b>{preview.data.person}</b>. Your own Captain
                key is created for it and your use of this app is recorded under your name.
              </Alert>
            )}
            {error && <Alert color="red">{error}</Alert>}
            {preview.data && (
              <Group>
                <Button onClick={() => act("approve")} loading={busy}>
                  This is my computer: approve
                </Button>
                <Button variant="default" onClick={() => act("deny")} disabled={busy}>
                  Not me
                </Button>
              </Group>
            )}
          </Stack>
        </Card>
      )}
    </Stack>
  );
}
