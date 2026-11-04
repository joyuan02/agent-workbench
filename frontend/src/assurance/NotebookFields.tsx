import { Field } from "../components/ui";
export const uid = (prefix: string) =>
  prefix + crypto.randomUUID().replaceAll("-", "").slice(0, 10);
export const field = (
  label: string,
  value: string,
  change: (v: string) => void,
  rows = 2,
) => (
  <Field label={label}>
    <textarea
      rows={rows}
      value={value}
      onChange={(e) => change(e.target.value)}
    />
  </Field>
);
