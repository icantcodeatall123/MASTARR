//! The server: `server\mastarr-server.exe`, started hidden and kept running (backend/mastarr/desktop.py is its side).

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x0000_4000;
const MARK: &str = "@mastarr ";
/// The server closes its connections and its database when its stdin closes; it's killed if that takes longer.
const STOP_WITHIN: Duration = Duration::from_secs(25);
/// Crashes in a row before the app stops starting it again.
const CRASHES: usize = 3;
const CRASH_WINDOW: Duration = Duration::from_secs(300);
const PORT_RETRY: Duration = Duration::from_secs(10);

#[derive(Debug, Clone)]
pub enum Event {
    /// It answers on this port now.
    Answering(u16),
    PortInUse(u16),
    /// It keeps stopping by itself.
    Broken,
    /// An update is downloaded.
    Update(String),
    /// It stopped so that this installer can run.
    Install(PathBuf),
}

struct State {
    child: Option<Child>,
    /// Which start this is, so a late kill never hits the next one.
    generation: u32,
    stdin: Option<ChildStdin>,
    /// The app is quitting: don't start it again.
    ended: bool,
    /// It was asked to stop, so this end isn't a crash.
    asked: bool,
    running: bool,
}

#[derive(Clone)]
pub struct Server(Arc<Mutex<State>>);

impl Server {
    /// Starts the server and keeps it running until `stop`.
    pub fn start(exe: PathBuf, data: PathBuf, tell: impl Fn(Event) + Send + Sync + 'static) -> Server {
        let server = Server(Arc::new(Mutex::new(State { child: None, generation: 0, stdin: None, ended: false, asked: false, running: true })));
        let (me, tell) = (server.clone(), Arc::new(tell));
        thread::spawn(move || {
            me.supervise(&exe, &data, &tell);
            me.0.lock().unwrap().running = false;
        });
        server
    }

    fn supervise(&self, exe: &PathBuf, data: &PathBuf, tell: &Arc<impl Fn(Event) + Send + Sync + 'static>) {
        let mut crashes: VecDeque<Instant> = VecDeque::new();
        loop {
            let mut child = match spawn(exe, data) {
                Ok(child) => child,
                Err(_) => return tell(Event::Broken),
            };
            let stdout = child.stdout.take();
            let ended = {
                let mut state = self.0.lock().unwrap();
                state.stdin = child.stdin.take();
                state.child = Some(child);
                state.generation += 1;
                state.asked = false;
                state.ended
            };
            if ended {
                self.ask_to_stop();
            }
            let mut install: Option<PathBuf> = None;
            let mut port_in_use = None;
            // Its stdout ends when it does. Lines that aren't for the app are dropped: the log file has them.
            for line in stdout.into_iter().flat_map(|out| BufReader::new(out).lines().map_while(Result::ok)) {
                let Some(message) = line.strip_prefix(MARK).and_then(|m| serde_json::from_str::<serde_json::Value>(m).ok()) else {
                    continue;
                };
                let port = message["port"].as_u64().unwrap_or(5656) as u16;
                match message["event"].as_str() {
                    Some("ready") => {
                        let (me, tell) = (self.clone(), tell.clone());
                        thread::spawn(move || me.wait_for_answer(port, &*tell));
                    }
                    Some("port_in_use") => port_in_use = Some(port),
                    Some("update") => tell(Event::Update(message["version"].as_str().unwrap_or("").to_owned())),
                    Some("restart") => self.ask_to_stop(),
                    Some("install") => {
                        install = message["path"].as_str().map(PathBuf::from);
                        self.ask_to_stop();
                    }
                    _ => {}
                }
            }
            let (ended, asked) = {
                let mut state = self.0.lock().unwrap();
                state.stdin = None;
                if let Some(mut child) = state.child.take() {
                    finish(&mut child);
                }
                (state.ended, state.asked)
            };
            if let Some(path) = install {
                return tell(Event::Install(path));
            }
            if ended {
                return;
            }
            if let Some(port) = port_in_use {
                tell(Event::PortInUse(port));
                self.pause(PORT_RETRY);
            } else if !asked {
                let now = Instant::now();
                crashes.push_back(now);
                while crashes.front().is_some_and(|t| now.duration_since(*t) > CRASH_WINDOW) {
                    crashes.pop_front();
                }
                if crashes.len() >= CRASHES {
                    return tell(Event::Broken);
                }
                self.pause(Duration::from_secs(2));
            }
            if self.0.lock().unwrap().ended {
                return;
            }
        }
    }

    fn pause(&self, long: Duration) {
        let until = Instant::now() + long;
        while Instant::now() < until && !self.0.lock().unwrap().ended {
            thread::sleep(Duration::from_millis(200));
        }
    }

    fn wait_for_answer(&self, port: u16, tell: &impl Fn(Event)) {
        // a first start can take minutes: a big library's database being brought to a new version
        for _ in 0..6000 {
            if self.0.lock().unwrap().stdin.is_none() {
                return;
            }
            if std::net::TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_millis(500)).is_ok_and(|s| answers(s)) {
                return tell(Event::Answering(port));
            }
            thread::sleep(Duration::from_millis(100));
        }
    }

    fn ask_to_stop(&self) {
        let mut state = self.0.lock().unwrap();
        state.asked = true;
        state.stdin = None; // closes the pipe
        let (me, generation) = (self.clone(), state.generation);
        thread::spawn(move || {
            thread::sleep(STOP_WITHIN);
            let mut state = me.0.lock().unwrap();
            if state.generation == generation {
                if let Some(child) = &mut state.child {
                    let _ = child.kill();
                }
            }
        });
    }

    /// Restart into the downloaded update: the server checks it, then says where it is.
    pub fn install(&self) {
        if let Some(stdin) = &mut self.0.lock().unwrap().stdin {
            let _ = stdin.write_all(b"install\n").and_then(|()| stdin.flush());
        }
    }

    /// Stops the server for good and waits until it's gone.
    pub fn stop(&self) {
        self.0.lock().unwrap().ended = true;
        self.ask_to_stop();
        let until = Instant::now() + STOP_WITHIN + Duration::from_secs(2);
        while self.0.lock().unwrap().running && Instant::now() < until {
            thread::sleep(Duration::from_millis(50));
        }
    }
}

/// The socket opens before the app behind it is ready: ask for a page and wait for a reply.
fn answers(mut stream: std::net::TcpStream) -> bool {
    use std::io::Read;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let mut first = [0u8; 12];
    stream.write_all(b"GET /api/v1/auth/status HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n").is_ok()
        && stream.read_exact(&mut first).is_ok()
        && first.starts_with(b"HTTP/1.1 200")
}

fn spawn(exe: &PathBuf, data: &PathBuf) -> std::io::Result<Child> {
    Command::new(exe)
        .current_dir(exe.parent().unwrap_or(exe))
        .env("MASTARR_CONFIG_DIR", data)
        .env("MASTARR_DESKTOP", "true")
        .env("MASTARR_EXIT_WITH_PARENT", "true")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        // what Python says when it can't even start; the log proper is data\logs
        .stderr(std::fs::File::create(data.join("server-errors.log")).map_or_else(|_| Stdio::null(), Stdio::from))
        // below normal: a library scan never takes the processor from what you're doing
        .creation_flags(CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
        .spawn()
}

/// Its stdout has ended, so the process is about to: wait for it, not for long.
fn finish(child: &mut Child) {
    let until = Instant::now() + Duration::from_secs(5);
    while Instant::now() < until {
        if !matches!(child.try_wait(), Ok(None)) {
            return;
        }
        thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
}
