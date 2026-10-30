import { useState } from "react";
import { useQuery } from "../hooks";
import { ErrorNote, Markdown } from "../components/ui";
function InputVersion({ id }: { id: string }) {
  const item = useQuery<{
    title: string;
    version: number;
    is_current: boolean;
    content: string;
    content_hash: string;
  }>("/artifacts/" + id);
  return (
    <details className="input-version">
      <summary>
        {item.data
          ? item.data.title +
            " · v" +
            item.data.version +
            (item.data.is_current ? "" : " · 历史")
          : id.slice(0, 8)}
      </summary>
      <ErrorNote message={item.error} />
      {item.data && (
        <>
          <small>
            {item.data.content_hash.slice(0, 12)} · {id}
          </small>
          <Markdown content={item.data.content} />
        </>
      )}
    </details>
  );
}
export function InputVersions({ ids }: { ids: string[] }) {
  const [open, setOpen] = useState(false);
  return ids.length ? (
    <details
      className="delivery-inputs"
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>实际引用的输入 · {ids.length} 个版本</summary>
      {open && ids.map((id) => <InputVersion key={id} id={id} />)}
    </details>
  ) : null;
}
