import { useState } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "../../src/components/ErrorBoundary";
import { InvocationDetails } from "../../src/agents/InvocationDetails";
import "../../src/styles/tokens.css";

const runId = "11111111-1111-4111-8111-111111111111";
const stepId = "22222222-2222-4222-8222-222222222222";
const parameters = new URLSearchParams(location.search);
const mode = parameters.get("mode");
const scope =
  parameters.get("scope") === "page"
    ? "page"
    : parameters.get("scope") === "invocation"
      ? "invocation"
      : "execution";

function Detail({ failed, target }: { failed: boolean; target: string }) {
  if (failed) throw new Error("PRIVATE_EXECUTION_PAYLOAD");
  return <p>当前详情：{target}</p>;
}

function Fixture() {
  const [failed, setFailed] = useState(false);
  const [target, setTarget] = useState("first");
  const [navigation, setNavigation] = useState("工作区");
  return (
    <main>
      <nav aria-label="主导航">
        <button onClick={() => setNavigation("智能体")}>智能体</button>
        <output aria-label="导航状态">{navigation}</output>
      </nav>
      <p>保留的聊天正文</p>
      <textarea aria-label="消息输入" />
      {mode === "history" ? (
        <InvocationDetails
          agentId="33333333-3333-4333-8333-333333333333"
          stepId={stepId}
          runId={runId}
        />
      ) : (
        <>
          <button onClick={() => setFailed(true)}>触发显示故障</button>
          <button onClick={() => setFailed(false)}>恢复数据</button>
          <button
            onClick={() => {
              setFailed(false);
              setTarget("second");
            }}
          >
            切换目标
          </button>
          <ErrorBoundary
            scope={scope}
            resetKey={target}
            ids={{
              runId,
              stepId: "PRIVATE_STEP_PAYLOAD",
              attemptId: "PRIVATE_ATTEMPT_PAYLOAD",
            }}
          >
            <Detail failed={failed} target={target} />
          </ErrorBoundary>
        </>
      )}
    </main>
  );
}

if (mode === "app") {
  await import("../../src/main");
} else {
  createRoot(document.getElementById("root")!, {
    onCaughtError() {},
  }).render(<Fixture />);
}
