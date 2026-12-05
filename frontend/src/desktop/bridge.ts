declare global {
  interface Window {
    __MAC_DESKTOP__?: true;
    __TAURI__?: {
      core: {
        invoke<T>(command: string, args: Record<string, unknown>): Promise<T>;
      };
    };
  }
}

export type DesktopFolder = {
  id: string;
  project_id: string;
  name: string;
  include_subdirectories: boolean;
};

export function isDesktop() {
  return window.__MAC_DESKTOP__ === true && Boolean(window.__TAURI__?.core);
}

export function chooseProjectFolder(
  projectId: string,
  includeSubdirectories: boolean,
) {
  const core = window.__TAURI__?.core;
  if (!isDesktop() || !core) throw new Error("请在 MAC 桌面应用中连接文件夹");
  return core.invoke<DesktopFolder | null>("connect_project_folder", {
    projectId,
    includeSubdirectories,
  });
}
