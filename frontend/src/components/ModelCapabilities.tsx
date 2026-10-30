import type { ConnectionConfig, ModelProfile } from "../types";
import { Field } from "./ui";
export function updateModelProfile(
  config: ConnectionConfig,
  index: number,
  patch: Partial<ModelProfile>,
): ConnectionConfig {
  const enableImages =
    patch.vision === true &&
    (config.adapter_id ?? "native-text") === "native-text" &&
    (config.adapter_version ?? "2") === "2";
  return {
    ...config,
    ...(enableImages
      ? { adapter_id: "native-media", adapter_version: "3" }
      : {}),
    model_profiles: (config.model_profiles ?? []).map((profile, position) =>
      position === index
        ? {
            ...profile,
            ...patch,
            source: "manual",
            updated_at: new Date().toISOString(),
          }
        : profile,
    ),
  };
}
export function ModelCapabilities({
  config,
  onChange,
}: {
  config: ConnectionConfig;
  onChange: (value: ConnectionConfig) => void;
}) {
  const profiles = config.model_profiles ?? [];
  const update = (index: number, patch: Partial<ModelProfile>) =>
    onChange(updateModelProfile(config, index, patch));
  return (
    <details className="channel-advanced">
      <summary>模型能力与请求名额</summary>
      <p className="muted">
        按此通道的实际模型或部署填写。留空表示未知；保存能力配置不会发起模型测试。
        为内置模型 API 连接启用图像输入时，会同时启用图片传输方式。
      </p>
      {profiles.map((p, index) => (
        <section className="memory-entry" key={index}>
          <Field label="模型 / 部署名称">
            <input
              required
              value={p.model}
              onChange={(e) => update(index, { model: e.target.value })}
            />
          </Field>
          <div className="form-grid">
            {(
              [
                ["context_tokens", "上下文容量", 10000000],
                ["max_output_tokens", "生成 Token 上限", 1048576],
              ] as const
            ).map(([key, label, max]) => (
              <Field label={label} key={key}>
                <input
                  type="number"
                  min={key === "context_tokens" ? 2048 : 100}
                  max={max}
                  placeholder="未知"
                  value={p[key] ?? ""}
                  onChange={(e) =>
                    update(index, {
                      [key]: e.target.value ? Number(e.target.value) : null,
                    })
                  }
                />
              </Field>
            ))}
          </div>
          <Field label="Chat 输出参数">
            <select
              value={p.token_parameter ?? ""}
              onChange={(e) =>
                update(index, { token_parameter: e.target.value || null })
              }
            >
              <option value="">沿用通道配置</option>
              <option>max_tokens</option>
              <option>max_completion_tokens</option>
            </select>
          </Field>
          <div className="form-grid">
            {(
              [
                ["streaming", "流式"],
                ["tools", "原生工具"],
                ["stream_usage", "流式用量"],
                ["temperature", "Temperature"],
                ["structured_output", "结构化输出"],
                ["vision", "图像输入"],
              ] as const
            ).map(([key, label]) => (
              <Field label={label} key={key}>
                <select
                  value={
                    p[key] === null || p[key] === undefined
                      ? ""
                      : String(p[key])
                  }
                  onChange={(e) =>
                    update(index, {
                      [key]:
                        e.target.value === ""
                          ? null
                          : e.target.value === "true",
                    })
                  }
                >
                  <option value="">未知</option>
                  <option value="true">支持</option>
                  <option value="false">不支持</option>
                </select>
              </Field>
            ))}
          </div>
          <div className="form-grid">
            {(
              [
                ["max_images", "单次图像数量上限", 100],
                ["max_image_bytes", "单张图像字节上限", 52428800],
              ] as const
            ).map(([key, label, max]) => (
              <Field
                key={key}
                label={label}
                help="仅填写此部署已确认的限制，留空为未知。"
              >
                <input
                  type="number"
                  min={1}
                  max={max}
                  placeholder="未知"
                  value={p[key] ?? ""}
                  onChange={(event) =>
                    update(index, {
                      [key]: event.target.value
                        ? Number(event.target.value)
                        : null,
                    })
                  }
                />
              </Field>
            ))}
          </div>
          <Field
            label="支持的推理强度"
            help="逗号分隔；只填写该模型文档支持的值。"
          >
            <input
              value={p.reasoning_efforts?.join(",") ?? ""}
              onChange={(e) =>
                update(index, {
                  reasoning_efforts: e.target.value
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean),
                })
              }
            />
          </Field>
          <Field label="输入计数">
            <select
              value={p.token_counting ?? "estimate"}
              onChange={(e) =>
                update(index, { token_counting: e.target.value })
              }
            >
              <option value="estimate">明确标注为估算</option>
              <option value="openai_count">Responses 原生计数接口</option>
            </select>
          </Field>
          <Field label="文档来源（可选）">
            <input
              value={p.source_url ?? ""}
              onChange={(e) =>
                update(index, { source_url: e.target.value || null })
              }
            />
          </Field>
          <small className="muted">
            人工配置 · {p.updated_at ?? "尚未记录时间"}
          </small>
          <button
            type="button"
            className="button ghost"
            onClick={() =>
              onChange({
                ...config,
                model_profiles: profiles.filter((_, i) => i !== index),
              })
            }
          >
            移除档案
          </button>
        </section>
      ))}
      <button
        type="button"
        className="button secondary"
        onClick={() =>
          onChange({
            ...config,
            model_profiles: [
              ...profiles,
              {
                model: profiles.some((p) => p.model === config.default_model)
                  ? ""
                  : config.default_model,
                source: "manual",
              },
            ],
          })
        }
      >
        添加模型能力
      </button>
      <Field
        label="账号分组（可选）"
        help="同一服务的多个密钥属于同一账号时，填写相同分组，共用请求名额。"
      >
        <input
          value={config.account_group ?? ""}
          onChange={(e) =>
            onChange({ ...config, account_group: e.target.value || null })
          }
        />
      </Field>
      <div className="form-grid">
        <Field label="账号并发请求上限">
          <input
            type="number"
            min={1}
            max={32}
            value={config.max_concurrent_calls ?? 2}
            onChange={(e) =>
              onChange({
                ...config,
                max_concurrent_calls: Number(e.target.value),
              })
            }
          />
        </Field>
        <Field label="每分钟请求上限">
          <input
            type="number"
            min={1}
            max={10000}
            placeholder="不额外限制"
            value={config.requests_per_minute ?? ""}
            onChange={(e) =>
              onChange({
                ...config,
                requests_per_minute: e.target.value
                  ? Number(e.target.value)
                  : null,
              })
            }
          />
        </Field>
      </div>
      <label className="inline-check">
        <input
          type="checkbox"
          checked={config.count_input_tokens ?? false}
          onChange={(e) =>
            onChange({ ...config, count_input_tokens: e.target.checked })
          }
        />
        生成前调用已配置的原生计数接口
      </label>
    </details>
  );
}
