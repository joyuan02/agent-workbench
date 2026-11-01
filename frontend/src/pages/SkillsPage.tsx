import {
  SkillImportDialog,
  SkillImportSummary,
  type SkillImportResult,
} from "../skills/SkillImportDialog";
import { SkillDetails } from "../skills/SkillDetails";
import { SkillCard } from "../skills/SkillCard";
import { SkillRenameDialog } from "../skills/SkillRenameDialog";
import { SkillBindings } from "../skills/SkillBindings";
import { CatalogDeleteDialog } from "../components/CatalogDeleteDialog";
import { MarkdownEditor } from "../components/MarkdownEditor";
import { useCallback, useState, type FormEvent } from "react";
import { Plus, Upload, X } from "lucide-react";
import { post } from "../api";
import { useQuery } from "../hooks";
import type { Skill } from "../types";
import { Empty, ErrorNote, Field, Loading, Modal } from "../components/ui";

export function SkillsPage({ onChanged }: { onChanged?: () => void }) {
  const skills = useQuery<Skill[]>("/skills", 5000);
  const [binding, setBinding] = useState<Skill>();
  const [bindingMessage, setBindingMessage] = useState<string>();
  const bind = (skill: Skill) => {
    setSelected(null);
    setLastImport(undefined);
    setBindingMessage(undefined);
    setBinding(skill);
  };
  const [create, setCreate] = useState(false);
  const [importing, setImporting] = useState(false);
  const [lastImport, setLastImport] = useState<SkillImportResult>();
  const [renaming, setRenaming] = useState<Skill | null>(null);
  const [deleting, setDeleting] = useState<Skill | null>(null);
  const [selected, setSelected] = useState<Skill | null>(null);
  const closeCreate = useCallback(() => setCreate(false), []);
  const closeSelected = useCallback(() => setSelected(null), []);
  const nameCounts = new Map<string, number>();
  for (const skill of skills.data || [])
    nameCounts.set(skill.name, (nameCounts.get(skill.name) || 0) + 1);
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Skills</h1>
          <p>保存专业方法与参考指令，为角色按任务绑定。</p>
        </div>
        <div className="skill-heading-actions">
          <button
            className="button secondary"
            onClick={() => setImporting(true)}
          >
            <Upload size={17} />
            导入 Skill
          </button>
          <button className="button primary" onClick={() => setCreate(true)}>
            <Plus size={17} />
            添加 Skill
          </button>
        </div>
      </div>
      <ErrorNote message={skills.error} />
      {bindingMessage && (
        <p role="status" className="notice">
          {bindingMessage}
        </p>
      )}
      {lastImport && !importing && (
        <div className="notice skill-import-summary" role="status">
          <SkillImportSummary result={lastImport} />
          <button
            className="icon-button"
            aria-label="关闭导入结果"
            onClick={() => setLastImport(undefined)}
          >
            <X size={16} />
          </button>
        </div>
      )}
      {skills.loading && <Loading />}
      <div className="skill-grid">
        {skills.data?.map((skill) => (
          <SkillCard
            key={skill.id}
            skill={skill}
            sameNameCount={nameCounts.get(skill.name)}
            onOpen={() => setSelected(skill)}
            onBind={() => bind(skill)}
            onRename={() => setRenaming(skill)}
            onDelete={() => setDeleting(skill)}
          />
        ))}
      </div>
      {!skills.loading && !skills.data?.length && (
        <Empty title="还没有 Skill">
          先保存一个常用方法，再到智能体编辑中绑定它。
        </Empty>
      )}
      {selected && (
        <SkillDetails
          skill={selected}
          onClose={closeSelected}
          onBind={() => bind(selected)}
          onRename={() => {
            setRenaming(selected);
            closeSelected();
          }}
          onDelete={() => {
            setDeleting(selected);
            closeSelected();
          }}
        />
      )}
      {renaming && (
        <SkillRenameDialog
          skill={renaming}
          onClose={() => setRenaming(null)}
          onSaved={() => {
            setRenaming(null);
            skills.refresh();
            onChanged?.();
          }}
        />
      )}
      {binding && (
        <SkillBindings
          skill={binding}
          onClose={() => setBinding(undefined)}
          onSaved={() => {
            setBinding(undefined);
            setBindingMessage(
              "绑定已保存，智能体配置已同步。之后提交的执行会使用新配置。",
            );
            skills.refresh();
            onChanged?.();
          }}
        />
      )}
      {deleting && (
        <CatalogDeleteDialog
          kind="skills"
          id={deleting.id}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            skills.refresh();
            onChanged?.();
          }}
        />
      )}
      {importing && (
        <SkillImportDialog
          onClose={() => setImporting(false)}
          onImported={(result) => {
            setLastImport(result);
            skills.refresh();
            onChanged?.();
          }}
        />
      )}
      {create && (
        <SkillEditor
          onClose={closeCreate}
          onSaved={() => {
            skills.refresh();
            closeCreate();
          }}
        />
      )}
    </>
  );
}

function SkillEditor({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [content, setContent] = useState("");
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(undefined);
    try {
      await post("/skills", { name, description, content });
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal title="添加 Skill" onClose={onClose} wide>
      <form onSubmit={submit}>
        <div className="form-grid">
          <Field label="名称">
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="用途">
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
        </div>
        <Field
          label="SKILL.md 内容"
          help="支持 Markdown；已有文件或完整包可通过“导入 Skill”添加。"
        >
          <MarkdownEditor
            required
            rows={13}
            className="code-input"
            maxLength={100000}
            value={content}
            onChange={(value) => setContent(value)}
            placeholder={"# 方法名称\n\n适用场景、执行步骤、参考与检查点。"}
          />
        </Field>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={saving}>
            {saving ? "保存中…" : "保存版本"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
