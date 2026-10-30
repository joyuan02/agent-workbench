import { Field } from "../components/ui";
import type { JsonSchema } from "./types";

export function SchemaFields({
  schema,
  value,
  onChange,
}: {
  schema: JsonSchema;
  value: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
}) {
  return (
    <>
      {Object.entries(schema.properties ?? {}).map(([key, field]) => {
        const update = (next: unknown) => onChange({ ...value, [key]: next });
        const current = value[key] ?? field.default;
        const required = schema.required?.includes(key);
        return (
          <Field key={key} label={field.title ?? key} help={field.description}>
            {field.enum ? (
              <select
                value={String(current ?? "")}
                required={required}
                onChange={(e) =>
                  update(
                    field.type === "integer"
                      ? Number(e.target.value)
                      : e.target.value,
                  )
                }
              >
                <option value="">请选择</option>
                {field.enum.map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            ) : field.type === "boolean" ? (
              <input
                type="checkbox"
                checked={current === true}
                onChange={(e) => update(e.target.checked)}
              />
            ) : field.type === "integer" || field.type === "number" ? (
              <input
                type="number"
                required={required}
                min={field.minimum}
                max={field.maximum}
                step={field.type === "integer" ? 1 : "any"}
                value={typeof current === "number" ? current : ""}
                onChange={(e) =>
                  update(
                    e.target.value === "" ? undefined : Number(e.target.value),
                  )
                }
              />
            ) : field.type === "object" && field.properties ? (
              <SchemaFields
                schema={field}
                value={(current as Record<string, unknown>) ?? {}}
                onChange={update}
              />
            ) : field.type === "string" ? (
              <input
                required={required}
                value={typeof current === "string" ? current : ""}
                minLength={field.minLength}
                maxLength={field.maxLength}
                onChange={(e) => update(e.target.value)}
              />
            ) : (
              <JsonValue
                value={current}
                onChange={update}
                required={required}
              />
            )}
          </Field>
        );
      })}
    </>
  );
}

function JsonValue({
  value,
  onChange,
  required,
}: {
  value: unknown;
  onChange: (v: unknown) => void;
  required?: boolean;
}) {
  return (
    <textarea
      required={required}
      rows={4}
      defaultValue={value === undefined ? "" : JSON.stringify(value, null, 2)}
      onChange={(e) => {
        try {
          onChange(JSON.parse(e.target.value));
          e.target.setCustomValidity("");
        } catch {
          e.target.setCustomValidity("请填写有效 JSON");
        }
      }}
    />
  );
}
