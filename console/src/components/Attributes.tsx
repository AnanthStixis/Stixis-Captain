import { Group, Text, Textarea } from "@mantine/core";
import { StatusBadge } from "./ui";

/** Attributes (ADR-011): facts such as department or data classification that the
 *  attribute rules in the signed policy can test. Edited as "name = value" lines. */
export type Attributes = Record<string, string>;

const NAME = /^[a-z][a-z0-9_]{0,39}$/;

export function attributesToText(a: Attributes | null | undefined): string {
  return Object.entries(a ?? {})
    .map(([k, v]) => `${k} = ${v}`)
    .join("\n");
}

/** Parse "name = value" lines (":" also works). Returns an error sentence for the first
 *  line that cannot be read; the server checks the rest (reserved names, lengths). */
export function textToAttributes(text: string): { attributes: Attributes; error: string | null } {
  const attributes: Attributes = {};
  const lines = text.split(/\r?\n/);
  for (const [i, raw] of lines.entries()) {
    const line = raw.trim();
    if (!line) continue;
    const m = /^([^=:]+)[=:](.*)$/.exec(line);
    const given = (m?.[1] ?? "").trim();
    if (!m || !given) return { attributes, error: `Line ${i + 1}: write it as name = value` };
    const name = given.toLowerCase();
    const value = (m[2] ?? "").trim();
    if (!NAME.test(name))
      return {
        attributes,
        error: `Line ${i + 1}: "${given}" must start with a letter and use only a-z, 0-9 and _`,
      };
    if (value) attributes[name] = value;
  }
  return { attributes, error: null };
}

export function AttributesInput({
  value,
  onChange,
  description,
  placeholder,
}: {
  value: string;
  onChange: (v: string) => void;
  description: string;
  placeholder: string;
}) {
  const { error } = textToAttributes(value);
  return (
    <Textarea
      label="Attributes"
      description={description}
      placeholder={placeholder}
      autosize
      minRows={2}
      maxRows={8}
      value={value}
      onChange={(e) => onChange(e.currentTarget.value)}
      error={error}
      styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
    />
  );
}

export function AttributeBadges({ attributes }: { attributes: Attributes | null | undefined }) {
  const entries = Object.entries(attributes ?? {});
  if (!entries.length) return <Text c="dimmed">—</Text>;
  return (
    <Group gap={6}>
      {entries.map(([k, v]) => (
        <StatusBadge key={k} tone="neutral" size="sm">
          {k}: {v}
        </StatusBadge>
      ))}
    </Group>
  );
}
