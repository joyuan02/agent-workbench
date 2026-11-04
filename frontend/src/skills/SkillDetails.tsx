import { useState } from "react";
import { ProfileEditor } from "../assurance/ProfileEditor";
import { Download, FileText } from "lucide-react";
import { downloadSkillFile, request } from "../api";
import { ErrorNote, Markdown, Modal } from "../components/ui";
import type { Skill, SkillFile } from "../types";

export function SkillDetails({
  skill,
  onClose,
  onRename,
  onDelete,
  onBind,
}: {
  skill: Skill;
  onClose: () => void;
  onRename?: () => void;
  onDelete?: () => void;
  onBind?: () => void;
}) {
  const [selected, setSelected] = useState<SkillFile>();
  const [preview, setPreview] = useState<{
    content: string;
    truncated: boolean;
  }>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  // Only one file request at a time, so a late response cannot replace a newer selection.
  const openFile = async (file: SkillFile) => {
    setError(undefined);
    setSelected(file);
    setPreview(undefined);
    if (!file.is_text) return;
    setLoading(true);
    try {
      setPreview(
        await request("/skills/" + skill.id + "/files/" + file.id + "/preview"),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取失败");
    } finally {
      setLoading(false);
    }
  };
  const download = async (file: SkillFile) => {
    try {
      await downloadSkillFile(skill.id, file.id, file.path);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "下载失败");
    }
  };
  return (
    <Modal title={skill.name} onClose={onClose} wide>
      <ProfileEditor skillId={skill.id} />
      {skill.source.commit && (
        <p className="skill-source">
          {skill.source.repository} · {skill.source.commit.slice(0, 12)}
          {skill.source.path && <span> / {skill.source.path}</span>}
        </p>
      )}
      {skill.source.name && !skill.source.commit && (
        <p className="skill-source">{skill.source.name}</p>
      )}
      <details className="skill-metadata">
        <summary>版本与指纹</summary>
        <p className="skill-source">版本 ID：{skill.id}</p>
        {skill.package_hash && (
          <p className="skill-source">完整包指纹：{skill.package_hash}</p>
        )}
        <p className="skill-source">正文指纹：{skill.content_hash}</p>
        <p className="skill-source">
          完整包指纹按原始文件计算，包含正文、参考文件、脚本及附件；仅换行不同的文本包在导入时复用已有版本。
        </p>
      </details>
      {Object.keys(skill.metadata).length > 0 && (
        <details className="skill-metadata">
          <summary>元数据</summary>
          <pre>{JSON.stringify(skill.metadata, null, 2)}</pre>
        </details>
      )}
      {skill.dependencies?.required_capability_ids?.length ? (
        <p className="notice">
          声明依赖：{skill.dependencies.required_capability_ids.join("、")}
          。请为使用它的智能体选择、授权并配置对应环境。
        </p>
      ) : null}
      <div className="skill-detail-tabs">
        <button
          type="button"
          className={!selected ? "active" : ""}
          disabled={loading}
          onClick={() => {
            setSelected(undefined);
            setPreview(undefined);
          }}
        >
          正文
        </button>
        <span>{skill.files.length} 个包内文件</span>
      </div>
      <div className="skill-detail-body">
        {skill.files.length > 0 && (
          <div className="skill-file-list" aria-label="包内文件">
            {skill.files.map((file) => (
              <div
                key={file.id}
                className={selected?.id === file.id ? "active" : ""}
              >
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => void openFile(file)}
                  title={file.path}
                >
                  <FileText size={14} />
                  <span>{file.path}</span>
                </button>
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => void download(file)}
                  aria-label={"下载 " + file.path}
                >
                  <Download size={14} />
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="skill-file-content">
          {!selected ? (
            <Markdown content={skill.content} />
          ) : loading ? (
            <p>正在读取…</p>
          ) : preview ? (
            <>
              <h3>{selected.path}</h3>
              {selected.path.toLowerCase().endsWith(".md") ? (
                <Markdown content={preview.content} />
              ) : (
                <pre>{preview.content}</pre>
              )}
              {preview.truncated && (
                <p className="notice">
                  预览显示前 200,000 个字符，完整内容请下载。
                </p>
              )}
            </>
          ) : (
            <p>此文件为二进制附件，请下载后查看。</p>
          )}
        </div>
      </div>
      <ErrorNote message={error} />
      <div className="notice">
        正文、文件清单和版本会固定到执行输入，参考内容按需读取。导入本身不会运行脚本或安装依赖；实际使用取决于运行时和已授予的权限。内容变化会保存为新版本，请为角色选择需要绑定的版本。
      </div>
      <div className="modal-actions">
        {onBind && (
          <button className="button primary" onClick={onBind}>
            绑定智能体 · {skill.binding_count ?? 0}
          </button>
        )}
        {onRename && (
          <button className="button secondary" onClick={onRename}>
            重命名
          </button>
        )}
        {onDelete && (
          <button className="button danger" onClick={onDelete}>
            删除 Skill
          </button>
        )}
      </div>
    </Modal>
  );
}
