//! Starts the Python brain and reads where to reach it.

use std::{
    env,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{Mutex, mpsc},
    thread,
    time::Duration,
};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, State};

const START_TIMEOUT: Duration = Duration::from_secs(20);

/// The first line that `tuxly serve` prints.
#[derive(Clone, Deserialize, Serialize)]
pub struct Connection {
    host: String,
    port: u16,
    token: String,
}

struct Running {
    child: Child,
    connection: Connection,
}

#[derive(Default)]
pub struct Brain(Mutex<Option<Running>>);

/// For now the brain runs from its virtual environment in this repository.
fn program() -> PathBuf {
    env::var_os("TUXLY_BRAIN").map_or_else(
        || Path::new(env!("CARGO_MANIFEST_DIR")).join("../../brain/.venv/bin/tuxly"),
        PathBuf::from,
    )
}

fn spawn(program: &Path) -> Result<Child, String> {
    // setpriv makes the kernel stop the brain when the window goes away, even after a crash.
    Command::new("setpriv")
        .args(["--pdeathsig", "TERM", "--"])
        .arg(program)
        .arg("serve")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|error| format!("Tuxly couldn’t start its background service: {error}"))
}

fn read_connection(child: &mut Child) -> Result<Connection, String> {
    let stdout = child.stdout.take().expect("stdout is piped");
    let (sender, receiver) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let _ = BufReader::new(stdout).read_line(&mut line);
        let _ = sender.send(line);
    });
    let line = receiver
        .recv_timeout(START_TIMEOUT)
        .map_err(|_| "Tuxly’s background service took too long to start. Try again.".to_string())?;
    serde_json::from_str(&line).map_err(|_| {
        "Tuxly’s background service closed while starting. The terminal that Tuxly was started \
         from shows why."
            .to_string()
    })
}

/// Return the running brain, or start one. It runs on a worker thread because starting blocks.
#[tauri::command(async)]
pub fn start_brain(
    app: AppHandle,
    brain: State<'_, Brain>,
    restart: bool,
) -> Result<Connection, String> {
    // Held until the end, so that two calls can't start two brains.
    let mut running = brain
        .0
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());

    if let Some(mut current) = running.take() {
        if !restart && matches!(current.child.try_wait(), Ok(None)) {
            let connection = current.connection.clone();
            *running = Some(current);
            return Ok(connection);
        }
        let _ = current.child.kill();
        let _ = current.child.wait();
    }

    let program = program();
    if !program.exists() {
        return Err(format!(
            "Tuxly’s background service isn’t installed. Follow “Developer setup” in README.md, \
             then try again.\nMissing: {}",
            program.display()
        ));
    }

    // The kernel's signal is tied to the thread that started the brain, and only the main thread
    // lasts as long as the window.
    let (sender, receiver) = mpsc::channel();
    app.run_on_main_thread(move || {
        let _ = sender.send(spawn(&program));
    })
    .map_err(|error| error.to_string())?;
    let mut child = receiver.recv().map_err(|error| error.to_string())??;

    match read_connection(&mut child) {
        Ok(connection) => {
            *running = Some(Running {
                child,
                connection: connection.clone(),
            });
            Ok(connection)
        }
        Err(message) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(message)
        }
    }
}
