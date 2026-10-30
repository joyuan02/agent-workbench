import type { ConnectionConfig } from "./types";

export const vendorLabels: Record<ConnectionConfig["vendor"], string> = {
  openai: "OpenAI · GPT",
  kimi: "Kimi · 月之暗面",
  qwen: "阿里云百炼 · Qwen",
  deepseek: "DeepSeek",
  compatible: "自定义兼容服务",
};

export function channelDefaults(
  vendor: ConnectionConfig["vendor"],
): ConnectionConfig {
  return {
    vendor,
    protocol: vendor === "openai" ? "responses" : "chat_completions",
    base_url:
      vendor === "openai"
        ? "https://api.openai.com/v1"
        : vendor === "qwen"
          ? "https://dashscope.aliyuncs.com/compatible-mode/v1"
          : vendor === "kimi"
            ? "https://api.moonshot.cn/v1"
            : vendor === "deepseek"
              ? "https://api.deepseek.com"
            : "",
    default_model:
      vendor === "qwen" ? "qwen-plus" : vendor === "kimi" ? "kimi-k2.6" : vendor === "deepseek" ? "deepseek-flash" : "",
    timeout_seconds: vendor === "kimi" ? 180 : 90,
    streaming: true,
    connect_timeout_seconds: 20,
    first_response_timeout_seconds: 180,
    idle_timeout_seconds: 90,
    total_timeout_seconds: 900,
    context_window_tokens: null,
    model_profiles: [],
    max_concurrent_calls: 2,
    stream_usage: false,
    requires_api_key: true,
    send_temperature: !["openai", "kimi", "deepseek"].includes(vendor),
    token_parameter: "max_tokens",
    enable_thinking: vendor === "deepseek" ? false : null,
  };
}
