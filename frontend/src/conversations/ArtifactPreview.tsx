import { useQuery } from "../hooks";
import { downloadArtifact } from "../api";
import { ErrorNote, Loading, Markdown, Modal } from "../components/ui";
import { useState } from "react";
import { DeliveryResources } from "../resources/DeliveryResources";

export function ArtifactPreview({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const artifact = useQuery<{ title: string; content: string }>(
    "/artifacts/" + id,
  );
  const [error, setError] = useState<string>();
  return (
    <Modal title={artifact.data?.title ?? "成果"} onClose={onClose} wide>
      <ErrorNote message={artifact.error || error} />
      {artifact.data ? (
        <Markdown content={artifact.data.content} />
      ) : (
        <Loading />
      )}
      <div className="modal-actions">
        <button
          className="button secondary"
          onClick={() =>
            void downloadArtifact(id).catch((cause) =>
              setError(cause instanceof Error ? cause.message : "下载失败"),
            )
          }
        >
          下载 Markdown
        </button>
      </div>
      <DeliveryResources artifactId={id} />
    </Modal>
  );
}
