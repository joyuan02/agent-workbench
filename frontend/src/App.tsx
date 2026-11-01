import { SettingsPage } from "./pages/SettingsPage";
import { useEffect, useState } from "react";
import {
  Bot,
  Cable,
  Layers3,
  MessageSquare,
  Settings2,
  Sun,
  Moon,
  PanelsTopLeft,
} from "lucide-react";
import { useTheme } from "./theme";
import { post } from "./api";
import { useQuery } from "./hooks";
import type { Agent, Health } from "./types";
import type { Conversation, TaskLocation } from "./conversations/types";
import { ErrorNote } from "./components/ui";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { WorkspacePage } from "./pages/WorkspacePage";
import { AgentsPage } from "./pages/AgentsPage";
import { ChannelsPage } from "./pages/ChannelsPage";
import { RunsPage } from "./pages/RunsPage";
import { SkillsPage } from "./pages/SkillsPage";
import {
  NavigationContext,
  parseDestination,
} from "./framework/NavigationContext";
import type { SettingsTab } from "./framework/NavigationContext";

type Page = "workspace" | "private" | "agents" | "runtime" | "settings";
function savedLocation(): {
  page: "workspace" | "private";
  selected: Record<"workspace" | "private", string | null>;
} {
  try {
    const saved = JSON.parse(
      sessionStorage.getItem("workbench-location") ?? "{}",
    );
    return {
      page: saved.page === "private" ? "private" : "workspace",
      selected: {
        workspace:
          typeof saved.selected?.workspace === "string"
            ? saved.selected.workspace
            : null,
        private:
          typeof saved.selected?.private === "string"
            ? saved.selected.private
            : null,
      },
    };
  } catch {
    return { page: "workspace", selected: { workspace: null, private: null } };
  }
}
const navigation = [
  { id: "workspace", label: "工作区", icon: Layers3 },
  { id: "private", label: "私聊", icon: MessageSquare },
  { id: "agents", label: "智能体", icon: Bot },
  { id: "runtime", label: "运行时", icon: Cable },
] as const;
export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [page, setPage] = useState<Page>(() => savedLocation().page);
  const [selected, setSelected] = useState<
    Record<"workspace" | "private", string | null>
  >(() => savedLocation().selected);
  useEffect(() => {
    if (page === "workspace" || page === "private")
      sessionStorage.setItem(
        "workbench-location",
        JSON.stringify({ page, selected }),
      );
  }, [page, selected]);
  const [taskFocus, setTaskFocus] = useState<TaskLocation>();
  const openTask = (location: TaskLocation) => {
    setTaskFocus({ ...location });
    setSelected((previous) => ({
      ...previous,
      [location.kind]: location.conversation_id,
    }));
    setPage(location.kind);
  };
  const [agentTab, setAgentTab] = useState("agents");
  const [configureAgentId, setConfigureAgentId] = useState<string | null>(null);
  const [runtimeTab, setRuntimeTab] = useState("connections");
  const [runId, setRunId] = useState<string | null>(null);
  const [previousPage, setPreviousPage] = useState<Page>("workspace");
  const [error, setError] = useState<string>();
  const [navigationRevision, setNavigationRevision] = useState(0);
  const [workspaceView, setWorkspaceView] = useState<{
    view: "experiments" | "board" | "task";
    revision: number;
  }>();
  const [settingsFocus, setSettingsFocus] = useState<{
    tab: SettingsTab;
    agentId?: string;
    capabilityId?: string;
  }>();
  const health = useQuery<Health>("/health", 5000);
  const agents = useQuery<Agent[]>("/agents", 10000);
  useEffect(() => {
    const configure = async (event: Event) => {
      const identity = (event as CustomEvent).detail?.agentId;
      if (typeof identity !== "string") return;
      try {
        await agents.refreshNow();
        setConfigureAgentId(identity);
        setAgentTab("agents");
        setPage("agents");
      } catch {
        setError("无法读取最新智能体配置，请稍后重试。");
      }
    };
    window.addEventListener("workbench-configure-agent", configure);
    return () =>
      window.removeEventListener("workbench-configure-agent", configure);
  }, [agents.refreshNow]);
  const openRun = (id: string) => {
    setRunId(id);
    setRuntimeTab("runs");
    setPage("runtime");
  };
  const openPrivate = async (agent: Agent) => {
    try {
      const item = await post<Conversation>("/conversations", {
        kind: "private",
        title: agent.name,
        members: [{ agent_version_id: agent.version_id }],
      });
      setSelected((previous) => ({ ...previous, private: item.id }));
      setPage("private");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "创建私聊失败");
    }
  };
  const navigate = (value: unknown) => {
    const destination = parseDestination(value);
    if (destination.kind === "task") {
      openTask({
        conversation_id: destination.conversation_id,
        kind: destination.conversation_kind,
        ...(destination.run_id ? { run_id: destination.run_id } : {}),
        ...(destination.step_id ? { step_id: destination.step_id } : {}),
      });
    } else if (destination.kind === "configuration") {
      if (page !== "settings") setPreviousPage(page);
      setSettingsFocus(
        destination.section === "permissions"
          ? { tab: "permissions", agentId: destination.agent_id }
          : { tab: "capabilities", capabilityId: destination.capability_id },
      );
      setPage("settings");
    } else {
      const target = destination.page;
      if (target === "scenarios") {
        setWorkspaceView({ view: "experiments", revision: Date.now() });
        setPage("workspace");
      } else if (target === "workspace" || target === "private") {
        setTaskFocus(undefined);
        setPage(target);
      } else if (target === "agents" || target === "skills") {
        setAgentTab(target);
        setPage("agents");
      } else if (target === "channels" || target === "runs") {
        setRuntimeTab(target === "channels" ? "connections" : "runs");
        if (target === "runs") setRunId(null);
        setPage("runtime");
      } else {
        if (page !== "settings") setPreviousPage(page);
        setSettingsFocus({ tab: target });
        setPage("settings");
      }
    }
    setNavigationRevision((revision) => revision + 1);
  };
  return (
    <NavigationContext.Provider
      value={{ navigate, revision: navigationRevision }}
    >
      <div className="workbench">
        <aside className="app-navigation">
          <div className="app-name" title="工作台" aria-label="工作台">
            <PanelsTopLeft size={23} />
          </div>
          <nav aria-label="主导航">
            {navigation.map((item) => (
              <button
                key={item.id}
                className={page === item.id ? "active" : ""}
                aria-current={page === item.id ? "page" : undefined}
                onClick={() => setPage(item.id)}
              >
                <item.icon size={19} />
                <span>{item.label}</span>
              </button>
            ))}
          </nav>
          <div className="app-bottom">
            <span
              className="worker-indicator"
              title={health.data?.active_workers ? "执行在线" : "执行离线"}
            >
              <i className={health.data?.active_workers ? "online" : ""} />
              <span>{health.data?.active_workers ? "在线" : "离线"}</span>
            </span>
            <button
              className="icon-button theme-toggle"
              aria-label={theme === "dark" ? "切换浅色主题" : "切换深色主题"}
              onClick={toggleTheme}
            >
              {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
            </button>
            <button
              className="icon-button"
              aria-label="设置"
              onClick={() => {
                if (page !== "settings") setPreviousPage(page);
                setSettingsFocus(undefined);
                setPage("settings");
              }}
            >
              <Settings2 size={17} />
            </button>
          </div>
        </aside>
        <main className={"application-main page-" + page}>
          <ErrorBoundary
            scope="page"
            resetKey={JSON.stringify([
              page,
              page === "workspace" || page === "private"
                ? selected[page]
                : null,
              agentTab,
              runtimeTab,
              runId,
              settingsFocus,
              navigationRevision,
            ])}
          >
            <ErrorNote message={error || health.error || agents.error} />
            {(page === "workspace" || page === "private") && (
              <WorkspacePage
                key={page}
                kind={page}
                agents={agents.data ?? []}
                selectedId={selected[page]}
                onSelect={(id) =>
                  setSelected((previous) => ({ ...previous, [page]: id }))
                }
                onOpenRun={openRun}
                onOpenTask={openTask}
                focus={taskFocus}
                requestedView={workspaceView}
              />
            )}
            {page === "agents" && (
              <div className="settings-page">
                <div className="inline-tabs">
                  <button
                    className={agentTab === "agents" ? "active" : ""}
                    onClick={() => setAgentTab("agents")}
                  >
                    智能体
                  </button>
                  <button
                    className={agentTab === "skills" ? "active" : ""}
                    onClick={() => setAgentTab("skills")}
                  >
                    Skills
                  </button>
                </div>
                {agentTab === "agents" ? (
                  <AgentsPage
                    configureAgentId={configureAgentId}
                    onConfigured={() => setConfigureAgentId(null)}
                    agents={agents.data ?? []}
                    onRefresh={agents.refresh}
                    liveReady={health.data?.legacy_live_ready ?? false}
                    onPrivate={(agent) => void openPrivate(agent)}
                    onOpenTask={openTask}
                    onOpenRun={openRun}
                  />
                ) : (
                  <SkillsPage onChanged={agents.refresh} />
                )}
              </div>
            )}
            {page === "runtime" && (
              <div className="settings-page">
                <div className="inline-tabs">
                  <button
                    className={runtimeTab === "connections" ? "active" : ""}
                    onClick={() => setRuntimeTab("connections")}
                  >
                    模型 API
                  </button>
                  <button
                    className={runtimeTab === "runs" ? "active" : ""}
                    onClick={() => setRuntimeTab("runs")}
                  >
                    执行记录
                  </button>
                </div>
                {runtimeTab === "connections" ? (
                  <ChannelsPage onChanged={health.refresh} />
                ) : (
                  <RunsPage selectedId={runId} onSelect={setRunId} />
                )}
              </div>
            )}
            {page === "settings" && (
              <SettingsPage
                key={navigationRevision}
                agents={agents.data ?? []}
                health={health.data}
                focusTab={settingsFocus?.tab}
                focusAgentId={settingsFocus?.agentId}
                focusCapabilityId={settingsFocus?.capabilityId}
                onClose={() => setPage(previousPage)}
                onChanged={() => {
                  agents.refresh();
                  health.refresh();
                }}
              />
            )}
          </ErrorBoundary>
        </main>
      </div>
    </NavigationContext.Provider>
  );
}
