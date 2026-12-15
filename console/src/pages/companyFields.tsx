// The company details form, shared by "Add a company" and the edit view.
import { Group, MultiSelect, Select, TextInput, Title } from "@mantine/core";

// ISO 3166-1 alpha-2. The names come from the browser, so they stay current.
const REGION_CODES = (
  "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ " +
  "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR " +
  "GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP " +
  "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ " +
  "NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW " +
  "SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ " +
  "UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW"
).split(" ");

const regionName = new Intl.DisplayNames(["en"], { type: "region" });
export const COUNTRIES: string[] = REGION_CODES.map((c) => regionName.of(c) ?? c).sort((a, b) => a.localeCompare(b, "en"));

// No commas in these names: the chosen ones are saved as one comma-separated text.
export const INDUSTRIES = [
  "Agriculture",
  "Automotive",
  "Banking",
  "Construction",
  "Consulting",
  "Education",
  "Energy and utilities",
  "Financial services",
  "Government",
  "Healthcare",
  "Hospitality and travel",
  "Insurance",
  "Legal",
  "Life sciences",
  "Manufacturing",
  "Media and entertainment",
  "Non-profit",
  "Professional services",
  "Real estate",
  "Retail",
  "Software and IT services",
  "Telecommunications",
  "Transport and logistics",
  "Other",
];
const INDUSTRY_LIMIT = 120; // what a company's record holds

export interface CompanyForm {
  company_name: string;
  email: string; // company email(s) or domain(s); the domain is what is saved
  country: string;
  industries: string[];
  org_admin_email: string;
  org_admin_name: string;
}

export const EMPTY_FORM: CompanyForm = {
  company_name: "",
  email: "",
  country: "",
  industries: [],
  org_admin_email: "",
  org_admin_name: "",
};

export const splitList = (v: string) => v.split(",").map((s) => s.trim()).filter(Boolean);

/** "Info@ABC.com, abc.in" -> ["abc.com", "abc.in"] */
export const domainsOf = (v: string) => [
  ...new Set(
    v
      .split(/[\s,;]+/)
      .map((s) => s.slice(s.lastIndexOf("@") + 1).toLowerCase())
      .filter(Boolean),
  ),
];

const industriesTooLong = (f: CompanyForm) => f.industries.join(", ").length > INDUSTRY_LIMIT;

export const formReady = (f: CompanyForm) =>
  !!f.company_name.trim() && /@/.test(f.org_admin_email) && !industriesTooLong(f);

/** The details as the API takes them. */
export const detailsOf = (f: CompanyForm) => ({
  company_name: f.company_name.trim(),
  domains: domainsOf(f.email),
  country: f.country,
  industry: f.industries.join(", "),
});

/** Keeps a value saved before the lists existed (e.g. "IN"), so editing does not lose it. */
const withCurrent = (list: string[], ...current: string[]) => [...list, ...current.filter((v) => v && !list.includes(v))];

export function CompanyFields({ value: f, onChange }: { value: CompanyForm; onChange: (f: CompanyForm) => void }) {
  const set = <K extends keyof CompanyForm>(k: K, v: CompanyForm[K]) => onChange({ ...f, [k]: v });
  return (
    <>
      <Group grow align="flex-start">
        <TextInput label="Company name" value={f.company_name} onChange={(e) => set("company_name", e.currentTarget.value)} required />
        <TextInput label="Email" placeholder="info@abc.com" value={f.email} onChange={(e) => set("email", e.currentTarget.value)} />
      </Group>
      <Group grow align="flex-start">
        <Select
          label="Country"
          placeholder="Choose a country"
          data={withCurrent(COUNTRIES, f.country)}
          value={f.country || null}
          onChange={(v) => set("country", v ?? "")}
          searchable
          clearable
          nothingFoundMessage="No country matches"
        />
        <MultiSelect
          label="Industry"
          placeholder={f.industries.length ? undefined : "Choose one or more"}
          data={withCurrent(INDUSTRIES, ...f.industries)}
          value={f.industries}
          onChange={(v) => set("industries", v)}
          searchable
          clearable
          hidePickedOptions
          error={industriesTooLong(f) ? "Too many industries chosen" : undefined}
        />
      </Group>
      <Title order={5}>Org admin</Title>
      <Group grow align="flex-start">
        <TextInput label="Org admin email" value={f.org_admin_email} onChange={(e) => set("org_admin_email", e.currentTarget.value)} required />
        <TextInput label="Name" value={f.org_admin_name} onChange={(e) => set("org_admin_name", e.currentTarget.value)} />
      </Group>
    </>
  );
}
