import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { FolderOpen, RefreshCw } from "lucide-react";
import { post, request } from "../api";
import {
  formatBytes,
  parseAttachment,
  type AttachmentSummary,
} from "../attachments/types";
import { ErrorNote, Modal } from "../components/ui";
import { useQuery } from "../hooks";
import { chooseProjectFolder, type DesktopFolder } from "./bridge";
import "./desktop.css";

type FileEntry = { id: string; relative_path: string; size: number };
type FileListing = { files: FileEntry[]; truncated: boolean };
type Destination = {
  conversationId: string;
  availableCount: number;
  availableBytes: number;
  onImport: (attachments: AttachmentSummary[]) => void;
};

function message(cause: unknown) {
  if (cause instanceof Error) return cause.message;
  return typeof cause === "string" ? cause : "本地文件操作失败";
}

export function ProjectFolders({
  projectId,
  destination,
  onBusyChange,
}: {
  projectId: string;
  destination?: Destination;
  onBusyChange?: (busy: boolean) => void;
}) {
  const folders = useQuery<DesktopFolder[]>(
    `/desktop/folders?project_id=${encodeURIComponent(projectId)}`,
  );
  const [folderId, setFolderId] = useState("");
  const [recursive, setRecursive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [revoke, setRevoke] = useState(false);
  const folder =
    folders.data?.find((item) => item.id === folderId) ?? folders.data?.[0];
  const operation = useRef(false);
  const changeBusy = (value: boolean) => {
    operation.current = value;
    setBusy(value);
    onBusyChange?.(value);
  };

  async function addFolder() {
    if (operation.current) return;
    changeBusy(true);
    setError(undefined);
    try {
      const added = await chooseProjectFolder(projectId, recursive);
      if (added) {
        setFolderId(added.id);
        setRevoke(false);
        folders.refresh();
      }
    } catch (cause) {
      setError(message(cause));
    } finally {
      changeBusy(false);
    }
  }

  async function revokeFolder(id: string) {
    if (operation.current) return;
    changeBusy(true);
    setError(undefined);
    try {
      await request(`/desktop/folders/${id}`, { method: "DELETE" });
      setFolderId("");
      setRevoke(false);
      folders.refresh();
    } catch (cause) {
      setError(message(cause));
    } finally {
      changeBusy(false);
    }
  }

  return (
    <div className="desktop-folders">
      <p className="muted">
        文件夹授权只应用于当前项目。选中的文件将复制到任务附件，修改原文件后可以再导入新版本。
      </p>
      <div className="desktop-folder-toolbar">
        <button
          type="button"
          className="button secondary"
          disabled={busy}
          onClick={() => void addFolder()}
        >
          <FolderOpen size={16} /> 连接文件夹
        </button>
        <label>
          <input
            type="checkbox"
            checked={recursive}
            disabled={busy}
            onChange={(e) => setRecursive(e.target.checked)}
          />
          包含子文件夹
        </label>
      </div>
      <ErrorNote message={error ?? folders.error} />
      {folders.loading && !folder && (
        <p role="status" className="muted">
          正在读取项目授权…
        </p>
      )}
      {!folders.loading && folders.data?.length === 0 && (
        <p className="desktop-file-empty">此项目还没有连接的文件夹</p>
      )}
      {folder && (
        <>
          <div className="desktop-folder-toolbar">
            <label className="desktop-folder-select">
              <span>已连接的文件夹</span>
              <select
                value={folder.id}
                disabled={busy || folders.loading}
                onChange={(e) => {
                  setFolderId(e.target.value);
                  setRevoke(false);
                }}
              >
                {folders.data?.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                    {item.include_subdirectories ? " · 含子文件夹" : ""}
                  </option>
                ))}
              </select>
            </label>
            {!revoke && (
              <button
                type="button"
                className="button ghost"
                disabled={busy || folders.loading}
                onClick={() => setRevoke(true)}
              >
                撤销授权
              </button>
            )}
          </div>
          {revoke && (
            <div className="desktop-revoke">
              <p>撤销后无法再浏览或导入该文件夹。已导入的附件会保留。</p>
              <div className="desktop-folder-toolbar">
                <button
                  type="button"
                  className="button secondary"
                  disabled={busy}
                  onClick={() => setRevoke(false)}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="button secondary"
                  disabled={busy}
                  onClick={() => void revokeFolder(folder.id)}
                >
                  确认撤销
                </button>
              </div>
            </div>
          )}
          {destination && !revoke && (
            <FolderListing
              key={`${folder.id}-${folder.include_subdirectories}`}
              folderId={folder.id}
              disabled={busy || folders.loading}
              onBusyChange={changeBusy}
              destination={destination}
            />
          )}
        </>
      )}
    </div>
  );
}

function FolderListing({
  folderId,
  disabled,
  onBusyChange,
  destination,
}: {
  folderId: string;
  disabled: boolean;
  onBusyChange: (busy: boolean) => void;
  destination: Destination;
}) {
  const path = `/desktop/folders/${folderId}`;
  const listing = useQuery<FileListing>(`${path}/files`);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const selected =
    listing.data?.files.filter((item) => selectedIds.includes(item.id)) ?? [];
  const total = selected.reduce((sum, item) => sum + item.size, 0);
  const matches =
    listing.data?.files.filter((item) =>
      item.relative_path
        .toLocaleLowerCase()
        .includes(query.trim().toLocaleLowerCase()),
    ) ?? [];

  async function importFiles() {
    setBusy(true);
    onBusyChange(true);
    setError(undefined);
    try {
      const result = await post<unknown[]>(`${path}/import`, {
        conversation_id: destination.conversationId,
        entries: selected.map((item) => item.id),
      });
      destination.onImport(result.map(parseAttachment));
    } catch (cause) {
      setError(message(cause));
    } finally {
      setBusy(false);
      onBusyChange(false);
    }
  }

  return (
    <div className="desktop-folder-results">
      <div className="desktop-folder-toolbar">
        <input
          type="search"
          aria-label="筛选可导入文件"
          placeholder="筛选文件名或路径"
          value={query}
          disabled={disabled}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button
          type="button"
          className="icon-button"
          aria-label="刷新文件列表"
          title="刷新文件列表"
          disabled={disabled || busy || listing.loading}
          onClick={() => {
            setSelectedIds([]);
            setError(undefined);
            listing.refresh();
          }}
        >
          <RefreshCw size={16} />
        </button>
      </div>
      <ErrorNote message={error ?? listing.error} />
      {listing.data?.truncated && (
        <p className="muted">
          文件较多，当前仅显示部分结果。可以连接更小范围的文件夹。
        </p>
      )}
      {listing.loading && (
        <p role="status" className="muted">
          正在读取文件列表…
        </p>
      )}
      {!listing.loading && !listing.error && matches.length === 0 && (
        <p className="desktop-file-empty">
          {query ? "没有匹配的文件" : "此文件夹没有可导入的文件"}
        </p>
      )}
      {matches.length > 0 && (
        <ul className="desktop-folder-list" aria-label="可导入的文件">
          {matches.map((item) => {
            const checked = selectedIds.includes(item.id);
            const exceedsBudget =
              selected.length >= destination.availableCount ||
              total + item.size > destination.availableBytes;
            return (
              <li key={item.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={
                      disabled ||
                      busy ||
                      listing.loading ||
                      (!checked && exceedsBudget)
                    }
                    onChange={() =>
                      setSelectedIds((ids) =>
                        checked
                          ? ids.filter((id) => id !== item.id)
                          : [...ids, item.id],
                      )
                    }
                  />
                  <span
                    className="desktop-file-name"
                    title={item.relative_path}
                  >
                    {item.relative_path}
                  </span>
                  <small>{formatBytes(item.size)}</small>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      <div className="desktop-folder-footer">
        <span role="status" className="muted">
          {busy
            ? "正在复制文件并创建附件…"
            : `已选 ${selected.length} 项${selected.length > 0 ? ` · ${formatBytes(total)}` : ""}`}
        </span>
        <button
          type="button"
          className="button primary"
          disabled={
            disabled ||
            busy ||
            listing.loading ||
            Boolean(listing.error) ||
            !selected.length ||
            selected.length > destination.availableCount ||
            total > destination.availableBytes
          }
          onClick={() => void importFiles()}
        >
          {busy ? "正在导入…" : "导入到当前任务"}
        </button>
      </div>
    </div>
  );
}

export function ProjectFilesDialog({
  projectId,
  destination,
  onClose,
}: {
  projectId: string;
  destination: Destination;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  return createPortal(
    <Modal title="项目文件" onClose={onClose} dismissible={!busy}>
      <ProjectFolders
        key={projectId}
        projectId={projectId}
        destination={destination}
        onBusyChange={setBusy}
      />
    </Modal>,
    document.body,
  );
}
