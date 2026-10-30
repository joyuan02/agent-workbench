import { useState } from "react";

export function Selections({
  label,
  options,
  selected,
  onChange,
}: {
  label: string;
  options: { id: string; name: string }[];
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const [search, setSearch] = useState("");
  return (
    <fieldset className="access-selections">
      <legend>{label}</legend>
      {options.length > 8 && (
        <input
          type="search"
          aria-label={"搜索" + label}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="搜索"
        />
      )}
      <div>
        {options
          .filter((o) => o.name.toLowerCase().includes(search.toLowerCase()))
          .map((o) => (
            <label key={o.id}>
              <input
                type="checkbox"
                checked={selected.includes(o.id)}
                onChange={(e) =>
                  onChange(
                    e.target.checked
                      ? [...selected, o.id]
                      : selected.filter((id) => id !== o.id),
                  )
                }
              />
              <span>{o.name}</span>
            </label>
          ))}
      </div>
      {!options.length && <small>暂无可选项</small>}
    </fieldset>
  );
}
