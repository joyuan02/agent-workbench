import { Component, type ReactNode } from "react";
import "../styles/error-boundary.css";

type BoundaryScope = "page" | "execution" | "invocation";
type BoundaryIds = {
  runId?: unknown;
  stepId?: unknown;
  attemptId?: unknown;
};
type BoundaryProps = {
  children: ReactNode;
  scope: BoundaryScope;
  resetKey: string;
  ids?: BoundaryIds;
};
type BoundaryState = { failed: boolean; resetKey: string };

const titles: Record<BoundaryScope, string> = {
  page: "页面内容暂时无法显示",
  execution: "执行详情暂时无法显示",
  invocation: "调用记录暂时无法显示",
};
const identifiers = [
  ["runId", "运行"],
  ["stepId", "步骤"],
  ["attemptId", "尝试"],
] as const;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Catch render failures locally without retaining private error payloads. */
export class ErrorBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { failed: false, resetKey: this.props.resetKey };

  static getDerivedStateFromError(): Partial<BoundaryState> {
    return { failed: true };
  }

  static getDerivedStateFromProps(
    props: BoundaryProps,
    state: BoundaryState,
  ): Partial<BoundaryState> | null {
    return props.resetKey === state.resetKey
      ? null
      : { failed: false, resetKey: props.resetKey };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const safeIds = identifiers.flatMap(([key, label]) => {
      const value = this.props.ids?.[key];
      return typeof value === "string" && uuid.test(value)
        ? [{ key, label, value }]
        : [];
    });
    return (
      <section
        className="error-boundary"
        data-scope={this.props.scope}
        role="alert"
        aria-label={titles[this.props.scope]}
      >
        <strong>{titles[this.props.scope]}</strong>
        <p>可以重试显示，或切换到其他内容。</p>
        {safeIds.length > 0 && (
          <dl className="error-boundary-identifiers">
            {safeIds.map(({ key, label, value }) => (
              <div key={key}>
                <dt>{label}</dt>
                <dd>
                  <code>{value}</code>
                </dd>
              </div>
            ))}
          </dl>
        )}
        <button
          className="button secondary"
          type="button"
          onClick={() => this.setState({ failed: false })}
        >
          重试显示
        </button>
      </section>
    );
  }
}
