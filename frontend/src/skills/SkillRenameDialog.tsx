import { useState, type FormEvent } from "react";
import { patch } from "../api";
import type { Skill } from "../types";
import { ErrorNote, Field, Modal } from "../components/ui";

export function SkillRenameDialog({
  skill,
  onClose,
  onSaved,
}: {
  skill: Skill;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(skill.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await patch("/skills/" + skill.id, {
        name: name.trim(),
        expected_revision: skill.revision,
      });
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "改名失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="重命名 Skill"
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form onSubmit={save}>
        <Field
          label="显示名称"
          help="只修改库内显示名称，包内文件、标识和绑定保持不变。"
        >
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            maxLength={100}
            disabled={busy}
            autoComplete="off"
          />
        </Field>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={onClose}
          >
            取消
          </button>
          <button className="button primary" disabled={busy || !name.trim()}>
            {busy ? "正在保存…" : "保存名称"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
