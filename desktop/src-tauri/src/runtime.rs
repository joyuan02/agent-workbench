use serde::Deserialize;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::Url;
use uuid::Uuid;

pub struct Runtime {
    pub origin: Url,
    pub session_token: String,
    pub bridge_token: String,
    process: Mutex<RuntimeProcess>,
}

struct RuntimeProcess {
    child: Child,
    input: Option<ChildStdin>,
}

#[derive(Deserialize)]
struct Ready {
    event: String,
    port: u16,
}

impl Runtime {
    pub fn start(resources: &Path, profile: &Path, source: Option<&Path>) -> io::Result<Self> {
        let session_token = Uuid::new_v4().to_string();
        let bridge_token = Uuid::new_v4().to_string();
        let log_dir = profile
            .parent()
            .filter(|path| !path.as_os_str().is_empty())
            .ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidInput, "数据目录不可放在磁盘根目录")
            })?;
        fs::create_dir_all(log_dir)?;
        let log_path = log_dir.join("desktop-runtime.log");
        let log = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log_path)?;
        let mut command = Command::new(resources.join("python/python.exe"));
        command
            .arg("-u")
            .arg(resources.join("scripts/desktop_runtime.py"))
            .arg("--data-dir")
            .arg(profile)
            .current_dir(resources)
            .env("WORKBENCH_DESKTOP_TOKEN", &session_token)
            .env("WORKBENCH_DESKTOP_BRIDGE_TOKEN", &bridge_token)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::from(log));
        if let Some(path) = source {
            command.arg("--import-from").arg(path);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut child = command.spawn()?;
        let stdout = child.stdout.take().expect("piped stdout");
        let input = child.stdin.take();
        let process = Mutex::new(RuntimeProcess { child, input });
        let (send, receive) = mpsc::sync_channel(1);
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            let ready = reader
                .read_line(&mut line)
                .and_then(|_| serde_json::from_str::<Ready>(&line).map_err(io::Error::other));
            let _ = send.send(ready);
            let _ = io::copy(&mut reader, &mut io::sink());
        });
        let ready = match receive.recv_timeout(Duration::from_secs(180)) {
            Ok(Ok(ready)) if ready.event == "ready" && ready.port != 0 => ready,
            _ => {
                return Err(io::Error::other(format!(
                    "本地服务启动失败。启动日志位于 {}",
                    log_path.display()
                )))
            }
        };
        Ok(Self {
            origin: Url::parse(&format!("http://127.0.0.1:{}/", ready.port))
                .expect("valid bound port"),
            session_token,
            bridge_token,
            process,
        })
    }

    pub fn stop(&self) {
        if let Ok(mut process) = self.process.lock() {
            process.stop();
        }
    }
}

impl RuntimeProcess {
    fn stop(&mut self) {
        if self.child.try_wait().ok().flatten().is_some() {
            return;
        }
        if let Some(mut input) = self.input.take() {
            let _ = input.write_all(b"shutdown\n");
        }
        let deadline = Instant::now() + Duration::from_secs(12);
        while Instant::now() < deadline {
            if self.child.try_wait().ok().flatten().is_some() {
                return;
            }
            thread::sleep(Duration::from_millis(75));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for RuntimeProcess {
    fn drop(&mut self) {
        self.stop();
    }
}
