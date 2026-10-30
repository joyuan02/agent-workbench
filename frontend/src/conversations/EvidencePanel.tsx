import { useState, type FormEvent } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field, DateText } from "../components/ui";
const kinds = {
  given_fact: "给定事实",
  calculation: "计算",
  inference: "推断",
  assumption: "假设",
  revision: "修订",
};
type Kind = keyof typeof kinds;
type Annotation = {
  id: string;
  kind: Kind;
  text: string;
  basis: string;
  calculation?: { expression?: string; result?: string };
  created_at: number;
};
export function EvidencePanel({
  artifactId,
  readOnly = false,
}: {
  artifactId: string;
  readOnly?: boolean;
}) {
  const rows = useQuery<Annotation[]>(
    "/artifacts/" + artifactId + "/annotations",
  );
  const [kind, setKind] = useState<Kind>("assumption"),
    [text, setText] = useState(""),
    [basis, setBasis] = useState(""),
    [expression, setExpression] = useState("");
  const [error, setError] = useState<string>(),
    [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await post("/artifacts/" + artifactId + "/annotations", {
        kind,
        text,
        basis,
        expression: kind === "calculation" ? expression : "",
      });
      setText("");
      setBasis("");
      setExpression("");
      rows.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className="delivery-evidence">
      <summary>依据与计算 · {rows.data?.length ?? 0}</summary>
      <p className="muted">
        标记由用户添加，未验证真实性。计算只核对算式，口径、数据来源仍需审查。
      </p>
      {rows.data?.map((a) => (
        <article className="evidence-item" key={a.id}>
          <strong>{kinds[a.kind]}</strong> <DateText value={a.created_at} />
          <p>{a.text}</p>
          {a.basis && <small>依据：{a.basis}</small>}
          {a.calculation?.result && (
            <code>
              {a.calculation.expression} = {a.calculation.result} · 算术已核对
            </code>
          )}
        </article>
      ))}
      {!readOnly && (
        <form onSubmit={submit}>
          <Field label="依据类型">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as Kind)}
            >
              {Object.entries(kinds).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          <Field label="对应内容">
            <textarea
              required
              maxLength={4000}
              rows={2}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
          <Field label="来源、口径或修订说明">
            <textarea
              maxLength={4000}
              rows={2}
              value={basis}
              onChange={(e) => setBasis(e.target.value)}
            />
          </Field>
          {kind === "calculation" && (
            <Field
              label="算式"
              help="支持数字、括号和加减乘除，例如 (20-5)/20*100。"
            >
              <input
                required
                maxLength={200}
                value={expression}
                onChange={(e) => setExpression(e.target.value)}
              />
            </Field>
          )}
          <button className="button secondary" disabled={busy}>
            添加标记
          </button>
        </form>
      )}
      <ErrorNote message={error || rows.error} />
    </details>
  );
}
