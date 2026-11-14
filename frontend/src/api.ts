const tokenKey = "workbench-access-token";

function validationMessage(item: {
  msg: string;
  type?: string;
  loc?: (string | number)[];
}) {
  const labels: Record<string, string> = {
    title: "名称",
    name: "名称",
    lower_bounds: "最低值",
    upper_bounds: "最高值",
    max_steps: "场景步数保护",
    requires_at_least: "动作前置条件",
    repetitions: "重复次数",
    agent_plans: "智能体方案",
    position: "参与位置",
    instruction: "任务说明",
    template_id: "场景模板",
    negotiation: "谈判配置",
    policies: "报价策略",
    environment: "场景定义",
    positions: "参与位置",
    cases: "案例",
    strategies: "比较方案",
    initial: "初始状态",
    changes: "动作变化",
    goals_at_least: "目标",
    bindings: "成员位置",
    agent_id: "智能体",
    actions: "动作",
    project_id: "项目",
    expected_revision: "配置版本",
  };
  const path = (item.loc ?? [])
    .filter((k) => k !== "body")
    .map((k) => (typeof k === "number" ? `第${k + 1}项` : (labels[k] ?? k)))
    .join(" → ");
  if (item.type === "missing") return `请填写${path || "必填内容"}`;
  if (item.type === "extra_forbidden")
    return `${path}不属于此类输入，请检查导入的内容类型`;
  if (item.type === "json_invalid")
    return "JSON 格式有误，请检查引号、逗号和括号";
  const message = item.msg.replace(/^Value error,\s*/, "");
  if (/[\u4e00-\u9fff]/.test(message))
    return path ? `${path}：${message}` : message;
  const explanation = item.type?.startsWith("int_")
    ? "请填写整数"
    : item.type?.includes("greater_than")
      ? "低于允许的最小值"
      : item.type?.includes("less_than")
        ? "超过允许的最大值"
        : item.type?.includes("too_short")
          ? "内容或数量不足"
          : item.type?.includes("too_long")
            ? "内容或数量过多"
            : "格式或取值不符合要求";
  return `${path || "输入内容"}：${explanation}`;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export function setAccessToken(token: string) {
  if (token.trim()) sessionStorage.setItem(tokenKey, token.trim());
  else sessionStorage.removeItem(tokenKey);
}

export function getAccessToken() {
  return sessionStorage.getItem(tokenKey) ?? "";
}

export async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch("/api" + path, { ...options, headers });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      message =
        body.message ||
        (Array.isArray(body.detail)
          ? body.detail.map(validationMessage).join("；")
          : body.detail) ||
        message;
    } catch {
      /* The status remains useful when no JSON body is available. */
    }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const post = <T>(path: string, body: unknown, headers?: HeadersInit) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body), headers });
export const patch = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "PATCH", body: JSON.stringify(body) });

export async function downloadArtifact(id: string) {
  const headers = new Headers();
  if (getAccessToken())
    headers.set("Authorization", `Bearer ${getAccessToken()}`);
  const response = await fetch(`/api/artifacts/${id}/download`, { headers });
  if (!response.ok) throw new ApiError(response.status, "成果下载失败");
  const objectUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = `artifact-${id.slice(0, 8)}.md`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

export async function downloadSkillFile(
  skillId: string,
  fileId: string,
  name: string,
) {
  const headers = new Headers();
  if (getAccessToken())
    headers.set("Authorization", "Bearer " + getAccessToken());
  const response = await fetch("/api/skills/" + skillId + "/files/" + fileId, {
    headers,
  });
  if (!response.ok) throw new ApiError(response.status, "文件下载失败");
  const objectUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = name.split("/").pop() || "skill-file";
  link.click();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

export async function downloadExport(
  artifactId: string,
  index: number,
  name: string,
) {
  const headers = new Headers();
  if (getAccessToken())
    headers.set("Authorization", "Bearer " + getAccessToken());
  const response = await fetch(`/api/artifacts/${artifactId}/files/${index}`, {
    headers,
  });
  if (!response.ok) throw new ApiError(response.status, "导出文件下载失败");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name.split("/").pop() || "export";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
