#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod runtime;

use rfd::{FileDialog, MessageButtons, MessageDialog, MessageDialogResult, MessageLevel};
use runtime::Runtime;
use std::error::Error;
use std::path::PathBuf;
use std::time::Duration;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::{Cookie, NewWindowResponse};
use tauri::{AppHandle, Manager, State, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const WINDOW: &str = "main";

#[derive(Default)]
struct LaunchOptions {
    profile: Option<PathBuf>,
    source: Option<PathBuf>,
    new_profile: bool,
}

impl LaunchOptions {
    fn read() -> Result<Self, Box<dyn Error>> {
        let mut options = Self::default();
        let mut args = std::env::args_os().skip(1);
        while let Some(flag) = args.next() {
            match flag.to_str() {
                Some("--profile-dir") => {
                    options.profile = Some(args.next().ok_or("缺少数据目录")?.into())
                }
                Some("--import-from") => {
                    options.source = Some(args.next().ok_or("缺少旧数据目录")?.into())
                }
                Some("--new-profile") => options.new_profile = true,
                _ => return Err("不支持的启动参数".into()),
            }
        }
        for path in options.profile.iter().chain(options.source.iter()) {
            if !path.is_absolute() {
                return Err("数据目录和旧数据目录必须使用绝对路径".into());
            }
        }
        if options.new_profile && options.source.is_some() {
            return Err("新建数据与导入旧数据不能同时选择".into());
        }
        Ok(options)
    }
}

#[derive(serde::Serialize)]
struct FolderChoice {
    project_id: String,
    path: PathBuf,
    include_subdirectories: bool,
}

#[tauri::command]
async fn connect_project_folder(
    window: WebviewWindow,
    runtime: State<'_, Runtime>,
    project_id: String,
    include_subdirectories: bool,
) -> Result<Option<serde_json::Value>, String> {
    if window.label() != WINDOW
        || !window
            .url()
            .is_ok_and(|url| url.origin() == runtime.origin.origin())
    {
        return Err("当前窗口无权连接文件夹".into());
    }
    let endpoint = runtime
        .origin
        .join("api/desktop/folders")
        .map_err(|e| e.to_string())?;
    let session_token = runtime.session_token.clone();
    let bridge_token = runtime.bridge_token.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let Some(path) = FileDialog::new()
            .set_parent(&window)
            .set_title("选择项目可读取的文件夹")
            .pick_folder()
        else {
            return Ok(None);
        };
        let client = reqwest::blocking::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(20))
            .build()
            .map_err(|_| "无法连接本地服务".to_string())?;
        let response = client
            .post(endpoint)
            .bearer_auth(session_token)
            .header("X-MAC-Desktop-Bridge", bridge_token)
            .json(&FolderChoice {
                project_id,
                path,
                include_subdirectories,
            })
            .send()
            .map_err(|_| "无法连接本地服务".to_string())?;
        let status = response.status();
        let result: serde_json::Value = response
            .json()
            .map_err(|_| "本地服务返回了无法识别的结果".to_string())?;
        if status.is_success() {
            Ok(Some(result))
        } else {
            Err(result
                .get("message")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("文件夹连接失败")
                .to_string())
        }
    })
    .await
    .map_err(|_| "系统文件夹选择器退出".to_string())?
}

fn external_link(url: &Url) {
    if matches!(url.scheme(), "https" | "http")
        && url.host().is_some()
        && url.username().is_empty()
        && url.password().is_none()
        && !matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"))
    {
        let _ = open::that_detached(url.as_str());
    }
}

fn show_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(WINDOW) {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn create_window(app: &AppHandle, runtime: Runtime) -> Result<(), Box<dyn Error>> {
    let origin = runtime.origin.clone();
    let navigation_origin = origin.origin();
    let popup_origin = origin.origin();
    let cookie = Cookie::build(("mac_desktop_session", runtime.session_token.clone()))
        .domain("127.0.0.1")
        .path("/")
        .http_only(true)
        .same_site(tauri::webview::cookie::SameSite::Lax)
        .build();
    app.manage(runtime);
    let window = WebviewWindowBuilder::new(app, WINDOW, WebviewUrl::App("index.html".into()))
        .title("MAC Workbench")
        .inner_size(1320.0, 860.0)
        .min_inner_size(720.0, 540.0)
        .visible(false)
        .initialization_script("Object.defineProperty(window, '__MAC_DESKTOP__', { value: true });")
        .on_navigation(move |url| {
            if url.origin() == navigation_origin
                || (url.host_str() == Some("tauri.localhost")
                    && matches!(url.path(), "/" | "/index.html"))
            {
                return true;
            }
            external_link(url);
            false
        })
        .on_new_window(move |url, _| {
            if url.origin() != popup_origin {
                external_link(&url);
            }
            NewWindowResponse::Deny
        })
        .build()?;
    window.set_cookie(cookie)?;
    window.navigate(origin)?;
    window.show()?;
    let show = MenuItem::with_id(app, "show", "打开 MAC Workbench", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "退出 MAC Workbench", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &quit])?;
    let mut tray = TrayIconBuilder::with_id("mac-workbench")
        .tooltip("MAC Workbench")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_window(app),
            "quit" => app.exit(0),
            _ => (),
        })
        .on_tray_icon_event(|tray, event| {
            if matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                }
            ) {
                show_window(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

fn launch(app: &AppHandle) -> Result<(), Box<dyn Error>> {
    let options = LaunchOptions::read()?;
    let profile = options
        .profile
        .unwrap_or(app.path().app_local_data_dir()?.join("profile"));
    let mut source = options.source;
    if !options.new_profile && source.is_none() && !profile.join("workbench.db").exists() {
        let choice = MessageDialog::new()
            .set_title("欢迎使用 MAC Workbench")
            .set_description("是否导入已有的 MAC 工作区？选择「是」后，请选择旧项目目录或旧 data 文件夹。选择「否」创建新工作区。")
            .set_buttons(MessageButtons::YesNoCancel)
            .show();
        match choice {
            MessageDialogResult::Yes => {
                source = FileDialog::new()
                    .set_title("选择旧 MAC 工作区或 data 文件夹")
                    .pick_folder();
                if source.is_none() {
                    app.exit(0);
                    return Ok(());
                }
            }
            MessageDialogResult::No => (),
            _ => {
                app.exit(0);
                return Ok(());
            }
        }
    }
    let resources = app.path().resource_dir()?.join("runtime");
    let app = app.clone();
    std::thread::spawn(move || {
        // WebView2 window creation must be dispatched from outside the event callback.
        let result = Runtime::start(&resources, &profile, source.as_deref())
            .map_err(|error| error.to_string())
            .and_then(|runtime| create_window(&app, runtime).map_err(|error| error.to_string()));
        if let Err(error) = result {
            let handle = app.clone();
            let _ = app.run_on_main_thread(move || startup_error(&handle, &error));
        }
    });
    Ok(())
}

fn startup_error(app: &AppHandle, error: &str) {
    MessageDialog::new()
        .set_title("MAC Workbench 无法启动")
        .set_level(MessageLevel::Error)
        .set_description(error)
        .show();
    app.exit(1);
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            show_window(app)
        }))
        .invoke_handler(tauri::generate_handler![connect_project_folder])
        .setup(|app| {
            if let Err(error) = launch(app.handle()) {
                startup_error(app.handle(), &error.to_string());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let answer = MessageDialog::new()
                    .set_title("关闭 MAC Workbench")
                    .set_description("是否继续在后台运行？选择「否」将退出应用和本地执行器。")
                    .set_buttons(MessageButtons::YesNoCancel)
                    .show();
                match answer {
                    MessageDialogResult::Yes => {
                        let _ = window.hide();
                    }
                    MessageDialogResult::No => window.app_handle().exit(0),
                    _ => (),
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("MAC desktop initialization failed");
    app.run(|app, event| {
        if let tauri::RunEvent::Exit = event {
            if let Some(runtime) = app.try_state::<Runtime>() {
                runtime.stop();
            }
        }
    });
}
