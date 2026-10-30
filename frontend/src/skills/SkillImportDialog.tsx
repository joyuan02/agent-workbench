import { useState, type FormEvent } from "react";
import { Check, FileUp, FolderOpen, Link } from "lucide-react";
import { post, request } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";

type Mode = "files" | "folder" | "github";
type ImportResult = {
  created: number;
  existing: number;
  restored?: number;
  skills: {
    id: string;
    name: string;
    file_count: number;
    status: "created" | "existing" | "restored";
  }[];
};
const modes = [
  { id: "files" as const, label: "文件", icon: FileUp },
  { id: "folder" as const, label: "文件夹", icon: FolderOpen },
  { id: "github" as const, label: "GitHub", icon: Link },
];

export function SkillImportDialog({
  onClose,
  onImported,
}: {
  onClose: () => void;
  onImported: () => void;
}) {
  const [mode, setMode] = useState<Mode>("files");
  const [files, setFiles] = useState<File[]>([]);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [result, setResult] = useState<ImportResult>();
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      let value: ImportResult;
      if (mode === "github") {
        value = await post<ImportResult>("/skills/import/github", { url });
      } else {
        if (!files.length) throw new Error("请先选择文件");
        const body = new FormData();
        body.append("mode", mode);
        for (const file of files)
          body.append(
            "files",
            file,
            mode === "folder"
              ? file.webkitRelativePath || file.name
              : file.name,
          );
        value = await request<ImportResult>("/skills/import/upload", {
          method: "POST",
          body,
        });
      }
      setResult(value);
      onImported();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "导入失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="导入 Skill"
      onClose={() => {
        if (!busy) onClose();
      }}
      wide
    >
      {result ? (
        <div className="skill-import-result" role="status">
          <p>
            <Check size={18} /> 已新增 {result.created} 个 Skill，
            {result.existing} 个相同版本已存在。
            {result.restored
              ? " 已恢复 " + result.restored + " 个已删除的 Skill。"
              : ""}
          </p>
          <ul>
            {result.skills.map((skill, index) => (
              <li key={skill.id + index}>
                <span>{skill.name}</span>
                <small>
                  {skill.file_count} 个文件 ·{" "}
                  {skill.status === "created"
                    ? "已导入"
                    : skill.status === "restored"
                      ? "已恢复"
                      : "已存在"}
                </small>
              </li>
            ))}
          </ul>
          <div className="modal-actions">
            <button className="button primary" onClick={onClose}>
              完成
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} aria-busy={busy}>
          <div
            className="skill-import-modes"
            role="tablist"
            aria-label="导入方式"
          >
            {modes.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={mode === id}
                disabled={busy}
                className={mode === id ? "active" : ""}
                onClick={() => {
                  setMode(id);
                  setFiles([]);
                  setError(undefined);
                }}
              >
                <Icon size={16} />
                {label}
              </button>
            ))}
          </div>
          {mode === "github" ? (
            <Field
              label="GitHub 链接"
              help="支持公开仓库、Skill 目录和 Markdown 文件链接。导入会固定到具体提交；私有仓库请下载后上传。"
            >
              <input
                type="url"
                required
                disabled={busy}
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://github.com/owner/repo/tree/main/skills/example"
              />
            </Field>
          ) : (
            <>
              <Field
                label={mode === "folder" ? "选择文件夹" : "选择文件"}
                help={
                  mode === "folder"
                    ? "保留目录结构，自动识别其中的 SKILL.md。"
                    : "支持 .md、.zip 和 ZIP 格式的 .skill。压缩包可包含多个 Skill。"
                }
              >
                <input
                  key={mode}
                  type="file"
                  required
                  disabled={busy}
                  multiple={mode === "folder" || mode === "files"}
                  accept={mode === "files" ? ".md,.zip,.skill" : undefined}
                  ref={(node) => {
                    if (node && mode === "folder")
                      node.setAttribute("webkitdirectory", "");
                  }}
                  onChange={(e) => setFiles(Array.from(e.target.files || []))}
                />
              </Field>
              {files.length > 0 && (
                <div className="skill-import-selection">
                  已选择 {files.length} 个文件 ·{" "}
                  {(
                    files.reduce((sum, file) => sum + file.size, 0) / 1024
                  ).toFixed(1)}{" "}
                  KiB
                </div>
              )}
            </>
          )}
          <div className="notice">
            自动读取名称与用途，保留包内文件。相同内容重复导入会复用已有版本；更新内容会新增版本。
          </div>
          <p className="skill-import-limits">
            每次最多 30 个 Skill、512 个文件；单文件 4 MiB，总大小 20
            MiB，压缩包 22 MiB。
          </p>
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
            <button className="button primary" disabled={busy}>
              {busy ? "正在导入…" : "导入"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
