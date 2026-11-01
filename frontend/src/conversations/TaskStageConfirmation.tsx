import { Modal } from "../components/ui";
import type { useTaskStage } from "./taskStages";

export function TaskStageConfirmation({
  control,
}: {
  control: ReturnType<typeof useTaskStage>;
}) {
  if (!control.confirmation) return null;
  return (
    <Modal title="结束本轮并完成任务" onClose={control.dismiss}>
      <p>
        “{control.confirmation.task.title}
        ”仍有可继续的执行。完成任务会结束本轮执行，已保存的内容和历史保留。
      </p>
      <div className="modal-actions">
        <button className="button secondary" onClick={control.dismiss}>
          保留当前执行
        </button>
        <button className="button primary" onClick={control.confirm}>
          结束执行并完成
        </button>
      </div>
    </Modal>
  );
}
