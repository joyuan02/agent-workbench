import { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { getAccessToken, setAccessToken } from "../api";
import { useQuery } from "../hooks";
import type { Agent, Health } from "../types";
import { Empty, ErrorNote, Field } from "../components/ui";
import { PermissionEditor } from "../permissions/PermissionEditor";
import { OperationsList } from "../permissions/OperationsList";
import { AuditPage } from "../permissions/AuditPage";
import type { Operation } from "../permissions/types";
import { CapabilitiesPage } from "./CapabilitiesPage";
import { EvaluationsPage } from "./EvaluationsPage";
import { ServiceConnectionsPage } from "../resources/ServiceConnectionsPage";
import { QqConnections } from "../resources/qq/QqConnections";
import { ScenariosPage } from "../experiments/SceneSettingsLink";
import { StorageCleanup } from "../resources/StorageCleanup";
import type { SettingsTab } from "../framework/NavigationContext";
import type { Project } from "../projects/types";
import { isDesktop } from "../desktop/bridge";
import { ProjectFolders } from "../desktop/ProjectFilesDialog";

function DesktopFilesSettings() {
  const projects = useQuery<Project[]>("/projects");
  const [projectId, setProjectId] = useState("");
  return (
    <section className="desktop-folders">
      <h2>本地文件夹授权</h2>
      <ErrorNote message={projects.error} />
      <Field label="项目">
        <select
          value={projectId}
          onChange={(e) => setProjectId(e.target.value)}
        >
          <option value="">选择项目</option>
          {projects.data?.map((project) => (
            <option value={project.id} key={project.id}>
              {project.title}
            </option>
          ))}
        </select>
      </Field>
      {projectId && <ProjectFolders key={projectId} projectId={projectId} />}
    </section>
  );
}

function General({
  health,
  onChanged,
}: {
  health?: Health;
  onChanged: () => void;
}) {
  const [token, setToken] = useState(getAccessToken());
  const [saved, setSaved] = useState(false);
  const desktop = isDesktop();
  return (
    <div className="access-general">
      <p className="muted">
        {desktop && "Windows 桌面版 · "}v{health?.version ?? "—"} ·{" "}
        {health?.active_workers ?? 0} 个执行进程
      </p>
      {desktop ? (
        <DesktopFilesSettings />
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setAccessToken(token);
            onChanged();
            setSaved(true);
          }}
        >
          <Field
            label="访问令牌"
            help="仅在后端启用访问令牌时填写；保存于当前浏览器会话。"
          >
            <input
              type="password"
              autoComplete="off"
              value={token}
              onChange={(e) => {
                setToken(e.target.value);
                setSaved(false);
              }}
            />
          </Field>
          <div className="access-save">
            <span role="status">{saved ? "已保存" : ""}</span>
            <button className="button primary">保存</button>
          </div>
        </form>
      )}
      <StorageCleanup />
    </div>
  );
}
function Pending({ onChanged }: { onChanged: () => void }) {
  const pending = useQuery<Operation[]>(
    "/permissions/operations?pending=true",
    1500,
  );
  return (
    <>
      <ErrorNote message={pending.error} />
      <OperationsList
        operations={pending.data ?? []}
        onChanged={() => {
          pending.refresh();
          onChanged();
        }}
      />
      {pending.data?.length === 0 && <Empty title="没有待确认变更" />}
    </>
  );
}
export function SettingsPage({
  agents,
  health,
  onClose,
  onChanged,
  focusTab,
  focusAgentId,
  focusCapabilityId,
}: {
  agents: Agent[];
  health?: Health;
  onClose: () => void;
  onChanged: () => void;
  focusTab?: SettingsTab;
  focusAgentId?: string;
  focusCapabilityId?: string;
}) {
  const [tab, setTab] = useState<string>(focusTab ?? "general");
  useEffect(() => {
    if (focusTab) setTab(focusTab);
  }, [focusTab]);
  return (
    <div className="settings-page access-page">
      <div className="page-heading">
        <h1>设置</h1>
        <button className="button secondary" onClick={onClose}>
          <ArrowLeft size={16} />
          返回
        </button>
      </div>
      <div className="inline-tabs" role="tablist" aria-label="设置分区">
        {[
          ["general", "通用"],
          ["permissions", "智能体管理权限"],
          ["capabilities", "能力目录"],
          ["services", "服务连接"],
          ["evaluation", "离线评估"],
          ["scenarios", "场景实验"],
          ["pending", "待确认"],
          ["audit", "操作记录"],
        ].map(([id, label]) => (
          <button
            role="tab"
            aria-selected={tab === id}
            className={tab === id ? "active" : ""}
            key={id}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "general" && <General health={health} onChanged={onChanged} />}
      {tab === "capabilities" && (
        <CapabilitiesPage focusCapabilityId={focusCapabilityId} />
      )}
      {tab === "services" && (
        <>
          <ServiceConnectionsPage />
          <QqConnections agents={agents} />
        </>
      )}
      {tab === "evaluation" && <EvaluationsPage />}
      {tab === "scenarios" && <ScenariosPage />}
      {tab === "permissions" && (
        <PermissionEditor
          agents={agents}
          onSaved={onChanged}
          focusAgentId={focusAgentId}
        />
      )}
      {tab === "pending" && <Pending onChanged={onChanged} />}
      {tab === "audit" && <AuditPage agents={agents} />}
    </div>
  );
}
