import { useQuery } from "../hooks";
import { ErrorNote } from "../components/ui";
import type { Capability } from "./types";
import type { ServiceConnection } from "../resources/types";
import { HelpTip } from "../components/HelpTip";

export function CapabilitySelector({
  value,
  onChange,
  label = "功能",
  showRequirements = false,
}: {
  value: string[];
  onChange: (value: string[]) => void;
  label?: string;
  showRequirements?: boolean;
}) {
  const catalog = useQuery<Capability[]>("/capabilities");
  const services = useQuery<ServiceConnection[]>(
    showRequirements ? "/service-connections" : null,
  );
  const resourceKinds = [
    ...new Set(
      (catalog.data ?? [])
        .filter(
          (capability) =>
            value.includes(capability.id) && capability.resource_kind,
        )
        .map((capability) => capability.resource_kind!),
    ),
  ];
  return (
    <div className="capability-selector" role="group" aria-label={label}>
      <ErrorNote message={catalog.error} />
      {catalog.data?.map((capability) => (
        <label className="check-row" key={capability.id}>
          <input
            type="checkbox"
            aria-label={capability.name}
            disabled={!capability.enabled && !value.includes(capability.id)}
            checked={value.includes(capability.id)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...value, capability.id]
                  : value.filter((id) => id !== capability.id),
              )
            }
          />
          <span title={capability.description}>
            {capability.name}
            <HelpTip label={capability.name}>
              {capability.id === "web.search" || capability.id === "web.read"
                ? "联网目前使用 Tavily。先在设置的服务连接中填写 Tavily API Key，再在本次任务或私聊中选择连接并开放联网。勾选这里只设置当前智能体的功能权限。"
                : capability.description}
            </HelpTip>
            {!capability.enabled ? "（已停用）" : ""}
          </span>
        </label>
      ))}
      {showRequirements &&
        resourceKinds.map((kind) => {
          const count = (services.data ?? []).filter(
            (service) =>
              service.kind === kind &&
              service.enabled &&
              service.has_credential &&
              service.available !== false,
          ).length;
          return (
            <small className="muted" key={kind}>
              {kind === "research"
                ? `搜索/网页：${services.loading ? "正在读取连接配置" : count ? `已配置 ${count} 个启用的服务连接，需在任务中选择并校验` : "尚无启用的服务连接，可在设置 → 服务连接中添加"}`
                : kind === "environment"
                  ? `工程工具：${services.loading ? "正在读取连接配置" : count ? `已配置 ${count} 个启用的执行环境，需在任务中选择并校验` : "尚无启用的执行环境，可在设置 → 服务连接中添加"}`
                  : kind === "diagnosis"
                    ? "任务诊断：在私聊中选择允许读取的目标任务与范围。"
                    : kind === "scenario"
                      ? "场景推演：在任务中关联场景及参与者。"
                      : `此功能需要在任务中提供 ${kind} 资源。`}
            </small>
          );
        })}
      {showRequirements && <ErrorNote message={services.error} />}
      {value
        .filter((id) => catalog.data && !catalog.data.some((c) => c.id === id))
        .map((id) => (
          <label className="check-row" key={id}>
            <input
              type="checkbox"
              checked
              onChange={() => onChange(value.filter((v) => v !== id))}
            />
            {id}（实现不可用）
          </label>
        ))}
    </div>
  );
}
