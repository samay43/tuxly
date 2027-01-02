//! Starts the Python brain and reads where to reach it.

use std::{
    collections::VecDeque,
    env,
    ffi::OsString,
    io::{self, BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
    sync::{Mutex, mpsc},
    thread::{self, JoinHandle},
    time::Duration,
};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, State, path::BaseDirectory};

const START_TIMEOUT: Duration = Duration::from_secs(20);
/// Enough for the end of a long Python error.
const MAX_DETAILS: usize = 50;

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

/// Why the brain didn't start, for the user, and what it printed, for a bug report.
#[derive(Serialize)]
pub struct Problem {
    message: String,
    details: String,
}

impl Problem {
    fn new(message: &str, details: impl ToString) -> Self {
        Self {
            message: message.to_string(),
            details: details.to_string(),
        }
    }

    fn not_started(error: impl ToString) -> Self {
        Self::new("Tuxly couldn’t start its background service.", error)
    }
}

/// The program that starts the brain, with its first arguments.
fn program(app: &AppHandle) -> Result<Vec<OsString>, Problem> {
    if let Some(program) = env::var_os("TUXLY_BRAIN") {
        return Ok(vec![program]);
    }
    if tauri::is_dev() {
        let program = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../brain/.venv/bin/tuxly");
        if !program.exists() {
            return Err(Problem::new(
                "Tuxly’s background service isn’t set up. Follow “Developer setup” in README.md, \
                 then try again.",
                format!("Missing: {}", program.display()),
            ));
        }
        return Ok(vec![program.into()]);
    }
    let python = app
        .path()
        .resolve("brain/bin/python3.12", BaseDirectory::Resource)
        .map_err(|error| {
            Problem::new("Tuxly can’t find its own files. Install it again.", error)
        })?;
    // Isolated, so that Python packages and settings of the user can't break or change the brain.
    Ok(vec![
        python.into(),
        "-I".into(),
        "-m".into(),
        "tuxly_brain".into(),
    ])
}

fn spawn(program: &[OsString]) -> io::Result<Child> {
    // setpriv makes the kernel stop the brain when the window goes away, even after a crash.
    Command::new("setpriv")
        .args(["--pdeathsig", "TERM", "--"])
        .args(program)
        .arg("serve")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
}

/// Passes on what the brain logs, and returns the last lines when it has ended.
fn follow_log(child: &mut Child) -> JoinHandle<String> {
    let stderr = child.stderr.take().expect("stderr is piped");
    thread::spawn(move || {
        let mut last = VecDeque::new();
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            // Not eprintln, which panics if nobody can read it.
            let _ = writeln!(io::stderr(), "{line}");
            if last.len() == MAX_DETAILS {
                last.pop_front();
            }
            last.push_back(line);
        }
        Vec::from(last).join("\n")
    })
}

fn read_connection(child: &mut Child) -> Result<Connection, &'static str> {
    let stdout = child.stdout.take().expect("stdout is piped");
    let (sender, receiver) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let _ = BufReader::new(stdout).read_line(&mut line);
        let _ = sender.send(line);
    });
    let line = receiver
        .recv_timeout(START_TIMEOUT)
        .map_err(|_| "Tuxly’s background service took too long to start. Try again.")?;
    serde_json::from_str(&line).map_err(|_| "Tuxly’s background service closed while starting.")
}

/// Return the running brain, or start one. It runs on a worker thread because starting blocks.
#[tauri::command(async)]
pub fn start_brain(
    app: AppHandle,
    brain: State<'_, Brain>,
    restart: bool,
) -> Result<Connection, Problem> {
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

    let program = program(&app)?;

    // The kernel's signal is tied to the thread that started the brain, and only the main thread
    // lasts as long as the window.
    let (sender, receiver) = mpsc::channel();
    app.run_on_main_thread(move || {
        let _ = sender.send(spawn(&program));
    })
    .map_err(Problem::not_started)?;
    let mut child = receiver
        .recv()
        .map_err(Problem::not_started)?
        .map_err(Problem::not_started)?;
    let log = follow_log(&mut child);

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
            Err(Problem::new(message, log.join().unwrap_or_default()))
        }
    }
}
