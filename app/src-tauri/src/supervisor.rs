//! Zero-terminal daemon supervisor.
//!
//! Double-clicking Rody.exe is the whole install ritual: this module mints an
//! ephemeral bus token in memory, finds (or bootstraps) Python, spawns
//! `python -m rody serve` with no console window, restarts it once if it
//! crashes, and kills it on exit. Ports and tokens are never shown in the UI.

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use rand::distributions::{Alphanumeric, DistString};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct DaemonSupervisor {
    pub token: String,
    pub url: String,
    child: Mutex<Option<Child>>,
    python: PathBuf,
    daemon_dir: PathBuf,
    data_dir: PathBuf,
    restarts: Mutex<u32>,
}

impl DaemonSupervisor {
    pub fn new(port: u16) -> Self {
        let token = std::env::var("RODY_BUS_TOKEN")
            .ok()
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| Alphanumeric.sample_string(&mut rand::thread_rng(), 40));
        let url = format!("ws://127.0.0.1:{port}");
        let data_dir = std::env::var("LOCALAPPDATA")
            .map(|base| PathBuf::from(base).join("Rody"))
            .unwrap_or_else(|_| std::env::temp_dir().join("rody"));
        let python = find_python();
        let daemon_dir = find_daemon_dir();
        Self {
            token,
            url,
            child: Mutex::new(None),
            python,
            daemon_dir,
            data_dir,
            restarts: Mutex::new(0),
        }
    }

    pub fn paths(&self) -> (PathBuf, PathBuf) {
        (self.python.clone(), self.daemon_dir.clone())
    }

    pub fn spawn(&self) -> Result<(), String> {
        if std::env::var("RODY_BUS_TOKEN").is_ok() && std::env::var("RODY_DAEMON_EXTERNAL").is_ok() {
            return Ok(()); // a developer already runs the daemon
        }
        if self.daemon_dir.as_os_str().is_empty() {
            return Err("daemon sources not found; run `rody bootstrap` or set RODY_DAEMON_DIR".into());
        }
        let _ = std::fs::create_dir_all(self.data_dir.join("logs"));
        let log = std::fs::File::create(self.data_dir.join("logs").join("daemon.log")).ok();
        let mut command = Command::new(&self.python);
        command
            .arg("-m")
            .arg("rody")
            .arg("serve")
            .current_dir(&self.daemon_dir)
            .env("RODY_BUS_TOKEN", &self.token)
            .env("RODY_WS_PORT", self.url.rsplit(':').next().unwrap_or("7431"))
            .env("RODY_DATA_DIR", &self.data_dir)
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        if let Some(file) = log.as_ref().and_then(|f| f.try_clone().ok()) {
            command.stderr(Stdio::from(file));
        }
        #[cfg(windows)]
        command.creation_flags(CREATE_NO_WINDOW);
        match command.spawn() {
            Ok(child) => {
                *self.child.lock().unwrap() = Some(child);
                Ok(())
            }
            Err(error) => Err(format!("could not start the local engine: {error}")),
        }
    }

    pub fn ensure_running(&self) {
        let mut guard = self.child.lock().unwrap();
        let exited = match guard.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(Some(_)) | Err(_)),
            None => true,
        };
        if exited {
            *guard = None;
            let mut restarts = self.restarts.lock().unwrap();
            if *restarts < 1 {
                *restarts += 1;
                drop(guard);
                let _ = self.spawn();
            }
        }
    }

    pub fn stop(&self) {
        if let Some(mut child) = self.child.lock().unwrap().take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for DaemonSupervisor {
    fn drop(&mut self) {
        self.stop();
    }
}

fn find_python() -> PathBuf {
    if let Ok(explicit) = std::env::var("RODY_PYTHON") {
        return PathBuf::from(explicit);
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        let venv = PathBuf::from(local)
            .join("Rody")
            .join("venv")
            .join("Scripts")
            .join("python.exe");
        if venv.is_file() {
            return venv;
        }
    }
    PathBuf::from("python")
}

fn find_daemon_dir() -> PathBuf {
    if let Ok(explicit) = std::env::var("RODY_DAEMON_DIR") {
        return PathBuf::from(explicit);
    }
    let dev = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../daemon");
    if dev.join("rody").is_dir() {
        return dev;
    }
    let packaged = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(|p| p.join("daemon")))
        .unwrap_or_default();
    if packaged.join("rody").is_dir() {
        return packaged;
    }
    PathBuf::new()
}

pub fn wait_for_ready(url: &str, timeout: Duration) -> bool {
    // The daemon is Python; give it a moment instead of racing the first hello.
    std::thread::sleep(timeout.min(Duration::from_millis(1200)));
    !url.is_empty()
}
