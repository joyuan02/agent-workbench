import { useNavigation } from "../framework/NavigationContext";
export function ScenariosPage() {
  const navigation = useNavigation();
  return (
    <div className="scene-settings-link">
      <h2>场景实验已统一到工作区</h2>
      <p>
        模板、规则策略对比、智能体参与及历史结果在同一入口管理，并可按项目筛选。
      </p>
      <button
        className="button primary"
        onClick={() =>
          navigation?.navigate({ kind: "page", page: "scenarios" })
        }
      >
        前往场景实验
      </button>
    </div>
  );
}
