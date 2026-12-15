//! Zero-terminal daemon supervisor.
//!
//! Double-clicking Rody.exe is the whole install ritual: this module mints an
//! ephemeral bus token in memory, finds (or bootstraps) Python, spawns
//! `python -m rody serve` with no console window, restarts it once if it
//! crashes, and kills it on exit. Ports and tokens are never shown in the UI.
//!
//! On a clean machine the venv does not exist yet. The supervisor then stays
//! dormant — `spawn()` reports "setup required" instead of crash-looping —
//! until the onboarding wizard finishes `bootstrap_runtime`.

use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use rand::distributions::{Alphanumeric, DistString};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct DaemonSupervisor {
    pub token: String,
    pub url: String,
    child: Mutex<Option<Child>>,
    daemon_dir: PathBuf,
    data_dir: PathBuf,
    restarts: Mutex<u32>,
    ready: AtomicBool,
}

impl DaemonSupervisor {
    pub fn new(port: u16, resource_dir: Option<PathBuf>) -> Self {
        let token = std::env::var("RODY_BUS_TOKEN")
            .ok()
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| Alphanumeric.sample_string(&mut rand::thread_rng(), 40));
        let url = format!("ws://127.0.0.1:{port}");
        let data_dir = std::env::var("LOCALAPPDATA")
            .map(|base| PathBuf::from(base).join("Rody"))
            .unwrap_or_else(|_| std::env::temp_dir().join("rody"));
        let executable = find_python();
        let daemon_dir = find_daemon_dir(resource_dir);
        // Dev checkouts can run with the system Python; an installed build
        // waits for the one-click runtime bootstrap.
        let ready = daemon_dir.join("rody").is_dir()
            && (cfg!(debug_assertions)
                || python_looks_like_venv(&executable)
                || std::env::var("RODY_PYTHON").is_ok());
        Self {
            token,
            url,
            child: Mutex::new(None),
            daemon_dir,
            data_dir,
            restarts: Mutex::new(0),
            ready: AtomicBool::new(ready),
        }
    }

    pub fn paths(&self) -> (PathBuf, PathBuf) {
        (find_python(), self.daemon_dir.clone())
    }

    pub fn is_ready(&self) -> bool {
        self.ready.load(Ordering::SeqCst)
    }

    pub fn mark_ready(&self) -> Result<(), String> {
        if !self.daemon_dir.join("rody").is_dir() {
            return Err("daemon sources are missing from the installer resources".into());
        }
        self.ready.store(true, Ordering::SeqCst);
        Ok(())
    }

    pub fn running(&self) -> bool {
        self.child.lock().unwrap().is_some()
    }

    pub fn spawn(&self) -> Result<(), String> {
        if std::env::var("RODY_BUS_TOKEN").is_ok() && std::env::var("RODY_DAEMON_EXTERNAL").is_ok() {
            return Ok(()); // a developer already runs the daemon
        }
        if self.daemon_dir.as_os_str().is_empty() {
            return Err("daemon sources not found; run `rody bootstrap` or set RODY_DAEMON_DIR".into());
        }
        if !self.is_ready() {
            return Err("Rody needs its one-click runtime first".into());
        }
        let _ = std::fs::create_dir_all(self.data_dir.join("logs"));
        let log = std::fs::File::create(self.data_dir.join("logs").join("daemon.log")).ok();
        let mut command = Command::new(find_python());
        command
            .arg("-m")
            .arg("rody")
            .arg("serve")
            .current_dir(&self.daemon_dir)
            .env("RODY_BUS_TOKEN", &self.token)
            .env("RODY_WS_PORT", self.url.rsplit(':').next().unwrap_or("7431"))
            .env("RODY_DATA_DIR", &self.data_dir)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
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
        if !self.is_ready() {
            return;
        }
        let mut guard = self.child.lock().unwrap();
        let exited = match guard.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(Some(_)) | Err(_)),
            None => true,
        };
        if exited {
            *guard = None;
            let mut restarts = self.restarts.lock().unwrap();
            // One automatic restart; after that the tray/onboarding must act.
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

fn python_looks_like_venv(path: &Path) -> bool {
    path.components().any(|part| part.as_os_str().eq_ignore_ascii_case("venv"))
}

/// Pick the preferred port, or a free ephemeral one when it is already taken.
///
/// A stale `rody serve`, another Rody instance or an unrelated process on 7431
/// must never leave the UI on "Daemon is not running": binding to port 0 asks
/// the OS for a free port that is passed to both the daemon and the HUD.
pub fn choose_port(preferred: u16) -> u16 {
    if let Ok(listener) = TcpListener::bind(("127.0.0.1", preferred)) {
        drop(listener);
        return preferred;
    }
    match TcpListener::bind(("127.0.0.1", 0)) {
        Ok(listener) => {
            let port = listener.local_addr().map(|addr| addr.port()).unwrap_or(0);
            drop(listener);
            if port > 0 { port } else { preferred }
        }
        Err(_) => preferred,
    }
}

pub fn find_python() -> PathBuf {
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

pub fn find_daemon_dir(resource_dir: Option<PathBuf>) -> PathBuf {
    if let Ok(explicit) = std::env::var("RODY_DAEMON_DIR") {
        return PathBuf::from(explicit);
    }
    let dev = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../daemon");
    if dev.join("rody").is_dir() {
        return dev;
    }
    if let Some(resources) = resource_dir {
        for candidate in [resources.join("daemon"), resources.join("resources").join("daemon")] {
            if candidate.join("rody").is_dir() {
                return candidate;
            }
        }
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


#[cfg(test)]
mod tests {
    use super::choose_port;
    use std::net::TcpListener;

    #[test]
    fn choose_port_returns_a_bindable_port_even_when_busy() {
        let held = TcpListener::bind(("127.0.0.1", 0)).expect("ephemeral listener");
        let busy = held.local_addr().unwrap().port();
        let chosen = choose_port(busy);
        assert_ne!(chosen, busy, "a busy preferred port must fall back");
        assert!(chosen > 0);
        drop(held);
        let probe = TcpListener::bind(("127.0.0.1", chosen));
        assert!(probe.is_ok(), "the fallback port must be bindable");
    }
}
