mod canary;
mod refresh;
mod source;
mod status;
#[cfg(test)]
mod tests;

use crate::{
    Date, Limits, Snapshot,
    api_schedule::TIMETABLE,
    auxiliary,
    fetch::{Book, Failure},
    http,
    sheets::Sheet,
    storage::{self, Stored},
    timer,
};
use chrono::{DateTime, FixedOffset, Timelike, Utc};
use serde::{Serialize, de::DeserializeOwned};
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::{
    fs::{self, File},
    io,
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, SystemTime},
};
use tokio::{sync::watch, time::Instant};

pub(crate) fn utc() -> DateTime<Utc> {
    SystemTime::now().into()
}
fn now() -> DateTime<FixedOffset> {
    utc().with_timezone(&FixedOffset::east_opt(7 * 3600).unwrap())
}
pub(crate) fn read<T: DeserializeOwned>(dir: &Path, name: &str) -> Option<T> {
    serde_json::from_slice(&fs::read(dir.join(name)).ok()?).ok()
}
pub(crate) fn write_json(dir: &Path, name: &str, value: &impl Serialize) -> io::Result<()> {
    storage::replace(&dir.join(name), |out| {
        Ok(serde_json::to_writer(out, value)?)
    })
}

pub(crate) fn save(dir: &Path, name: &str, value: &impl Serialize) {
    if let Err(e) = write_json(dir, name, value) {
        eprintln!("не удалось записать {name}: {e}");
    }
}
fn load(dir: &Path) -> Option<Arc<Snapshot>> {
    ["snapshot.json", "snapshot.prev.json"]
        .iter()
        .find_map(|file| {
            let data = read::<Stored>(dir, file)?;
            (!data.snapshot.groups.is_empty() && !data.snapshot.dates.is_empty())
                .then(|| Arc::new(data.snapshot))
        })
}
fn lock(dir: &Path, name: &str) -> io::Result<Option<File>> {
    let file = File::options()
        .create(true)
        .append(true)
        .open(dir.join(name))?;
    match file.try_lock() {
        Ok(()) => Ok(Some(file)),
        Err(std::fs::TryLockError::WouldBlock) => Ok(None),
        Err(std::fs::TryLockError::Error(e)) => Err(e),
    }
}

struct Settings {
    dir: PathBuf,
    hours: [u32; 2],
    interval: u32,
    before: i32,
    limits: Limits,
    days: u64,
    gid: Option<String>,
    freeze: bool,
    quiet: crate::Set<String>,
}

fn setting<T: DeserializeOwned>(name: &str, default: T) -> io::Result<T> {
    match std::env::var(format!("WHENSCLASS_{name}")) {
        Ok(v) => serde_json::from_str(&v)
            .map_err(|_| io::Error::other(format!("неверное значение WHENSCLASS_{name}"))),
        Err(_) => Ok(default),
    }
}

impl Settings {
    fn new(dir: PathBuf) -> io::Result<Self> {
        let limits = Limits::default();
        let cfg = Self {
            dir,
            hours: setting("ACTIVE_HOURS", [6, 23])?,
            interval: setting("REFRESH_MINUTES", 20)?,
            before: setting("REFRESH_BEFORE_LESSON_MINUTES", 20)?,
            days: setting("WINDOW_DAYS", 8)?,
            gid: std::env::var("WHENSCLASS_SHEET_GID")
                .ok()
                .filter(|s| !s.is_empty()),
            freeze: match std::env::var("WHENSCLASS_FREEZE")
                .unwrap_or_default()
                .to_lowercase()
                .as_str()
            {
                "1" | "true" | "on" | "yes" => true,
                "" | "0" | "false" | "off" | "no" => false,
                _ => return Err(io::Error::other("неверное значение WHENSCLASS_FREEZE")),
            },
            quiet: setting(
                "QUIET_GROUPS",
                ["ld-1126", "ld-926-1", "pk-926", "s-926"]
                    .map(String::from)
                    .into(),
            )?,
            limits: Limits {
                min_groups: setting("MIN_GROUPS", limits.min_groups)?,
                min_lessons: setting("MIN_LESSONS", limits.min_lessons)?,
                min_dates: setting("MIN_DATES", limits.min_dates)?,
                max_gap_days: setting("MAX_GAP_DAYS", limits.max_gap_days)?,
                max_days_ahead: setting("MAX_DAYS_AHEAD", limits.max_days_ahead)?,
                ..limits
            },
        };
        if cfg.hours[0] > cfg.hours[1]
            || cfg.hours[1] > 23
            || cfg.interval == 0
            || !(1..=366).contains(&cfg.days)
        {
            return Err(io::Error::other("неверное окно или частота обновления"));
        }
        Ok(cfg)
    }
}

#[derive(Debug)]
enum Issue {
    Download(Failure),
    Missing,
    Moved(Sheet),
    Format(String),
    Disk,
    Internal,
}
impl From<Failure> for Issue {
    fn from(e: Failure) -> Self {
        Self::Download(e)
    }
}
impl From<serde_json::Error> for Issue {
    fn from(_: serde_json::Error) -> Self {
        Self::Internal
    }
}

#[derive(Default)]
struct Job {
    source: source::Source,
    cleared: crate::Days<DateTime<Utc>>,
    recheck: bool,
    retryable: bool,
    retry: Option<timer::Failure>,
    book_retry: Option<(Date, u32, timer::Check)>,
    last: Option<(Date, u32)>,
    status: status::Status,
    snapshot: Option<Arc<Snapshot>>,
}

impl Job {
    fn open(cfg: &Settings) -> Self {
        Self {
            snapshot: load(&cfg.dir),
            status: status::Status::open(&cfg.dir),
            ..Self::default()
        }
    }

    async fn poll(
        &mut self,
        cfg: &Settings,
        book: &mut Book,
        at: DateTime<FixedOffset>,
    ) -> io::Result<()> {
        let day = at.date_naive();
        let minute = at.hour() * 60 + at.minute();
        if self.last == Some((day, minute))
            || !(cfg.hours[0]..=cfg.hours[1]).contains(&at.hour())
            || (!cfg.freeze && book.paused())
        {
            return Ok(());
        }
        let grid = self
            .snapshot
            .as_ref()
            .and_then(|s| s.bells.get(&day))
            .filter(|grid| !grid.is_empty())
            .unwrap_or_else(|| TIMETABLE.bells_on(day));
        let mut actions = timer::Plan {
            day,
            start: self.last.is_none().then_some(minute),
            hours: cfg.hours,
            interval: cfg.interval,
            before: cfg.before,
            starts: grid.values().map(|t| t[0].clone()).collect(),
            retry: self.retry,
            book_retry: self.book_retry,
            recheck: self.recheck,
        }
        .actions();
        let Some(action) = actions.remove(&minute) else {
            self.last = Some((day, minute));
            return Ok(());
        };
        let Some(_slot) = lock(&cfg.dir, "refresh.lock")? else {
            return Ok(());
        };
        self.last = Some((day, minute));
        if cfg.freeze {
            self.status.freeze(&cfg.dir, self.snapshot.is_some());
            return Ok(());
        }
        let mut turn = source::Turn {
            cfg,
            day,
            deadline: Instant::now() + Duration::from_secs(120),
            book,
            tabs: None,
            canary: false,
        };
        let mut fresh = None;
        let mut retry_list = false;
        if action.watch.is_some() && cfg.gid.is_none() {
            match turn.list().await {
                Ok(tabs) if turn.book.stale.is_none() => fresh = self.source.watch(&cfg.dir, tabs),
                Ok(_) => retry_list = turn.book.stale.is_some_and(|e| e.is_network()),
                Err(e) => retry_list = e.is_network(),
            }
        }
        let searched = fresh.is_some();
        let run = searched || action.refresh.is_some();
        if run {
            self.retryable = false;
            self.refresh(&mut turn, action.force || searched).await;
            if let Some(result) = fresh {
                self.source.watched(&cfg.dir, result);
            }
        }
        let end = now();
        let finish = if end.date_naive() == day {
            minute.max(60 * end.hour() + end.minute())
        } else {
            minute
        };
        if let Some(check) = action.watch {
            self.book_retry = retry_list.then_some((day, finish, check));
        }
        if run {
            self.retry = self.retryable.then_some(timer::Failure {
                day,
                minute: finish,
                check: action.refresh,
                force: action.force,
                searched,
            });
        }
        Ok(())
    }
}

type Current = (Option<Arc<Snapshot>>, bool);
async fn extra(
    cfg: &Settings,
    mut book: Book,
    current: watch::Receiver<Current>,
) -> io::Result<()> {
    let started = Instant::now();
    let mut state = auxiliary::State::default();
    loop {
        let (snapshot, healthy) = current.borrow().clone();
        if !cfg.freeze {
            state
                .tick(
                    &cfg.dir,
                    &mut book,
                    snapshot.as_deref(),
                    healthy,
                    now(),
                    cfg.hours,
                    started.elapsed().as_secs(),
                )
                .await;
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

async fn update(
    cfg: &Settings,
    mut book: Book,
    mut job: Job,
    tx: watch::Sender<Current>,
) -> io::Result<()> {
    loop {
        job.poll(cfg, &mut book, now()).await?;
        tx.send_replace((job.snapshot.clone(), job.status.healthy()));
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

fn book(dir: &Path) -> io::Result<Book> {
    Book::new(dir).map_err(|_| io::Error::other("не удалось настроить чтение таблицы"))
}

// Для запуска без systemd оставшийся после завершения сокет помешает
// следующему bind. Чужое имя и сокет, открытый systemd, не трогаем.
pub(crate) struct LocalSocket(PathBuf, u64);
impl Drop for LocalSocket {
    fn drop(&mut self) {
        if let Ok(meta) = self.0.symlink_metadata()
            && meta.file_type().is_socket()
            && meta.ino() == self.1
        {
            let _ = fs::remove_file(&self.0);
        }
    }
}

pub(crate) fn listener(
    path: PathBuf,
) -> io::Result<(tokio::net::UnixListener, Option<LocalSocket>)> {
    if path.as_os_str() != "systemd" {
        let listener = tokio::net::UnixListener::bind(&path)?;
        let inode = path.symlink_metadata()?.ino();
        return Ok((listener, Some(LocalSocket(path, inode))));
    }
    use std::os::{fd::FromRawFd, unix::net::UnixListener};
    if std::env::var("LISTEN_PID").ok().as_deref() != Some(&std::process::id().to_string())
        || std::env::var("LISTEN_FDS").as_deref() != Ok("1")
    {
        return Err(io::Error::other("ожидался один сокет от systemd"));
    }
    // systemd передаёт единственный слушающий сокет как fd 3. Забираем его
    // ровно один раз и закрываем исходный дескриптор до запуска дочерних процессов.
    let inherited = unsafe { UnixListener::from_raw_fd(3) };
    let listener = inherited.try_clone()?;
    drop(inherited);
    listener.local_addr()?;
    listener.set_nonblocking(true)?;
    Ok((tokio::net::UnixListener::from_std(listener)?, None))
}

#[tokio::main(worker_threads = 3)]
pub(crate) async fn serve(socket: PathBuf, dir: PathBuf) -> io::Result<()> {
    fs::create_dir_all(&dir)?;
    let _owner =
        lock(&dir, "service.lock")?.ok_or_else(|| io::Error::other("служба уже запущена"))?;
    let (listener, _path) = listener(socket)?;
    let cfg = Settings::new(dir.clone())?;
    let book = book(&dir)?;
    let mut job = Job::open(&cfg);
    if cfg.freeze {
        job.status.freeze(&dir, job.snapshot.is_some());
    }
    let (tx, rx) = watch::channel((job.snapshot.clone(), job.status.healthy()));
    let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    let deliver = !cfg.freeze;
    let cfg = Arc::new(cfg);
    let background = cfg.clone();
    let another = book.clone();
    let refresh = tokio::spawn(async move { update(&cfg, book, job, tx).await });
    let extras = tokio::spawn(async move { extra(&background, another, rx).await });
    tokio::select! {
        result=http::listen(listener,dir,deliver)=>result,
        result=refresh=>result?,
        result=extras=>result?,
        _=terminate.recv()=>Ok(()),
        _=tokio::signal::ctrl_c()=>Ok(()),
    }
}

#[tokio::main(flavor = "current_thread")]
pub(crate) async fn canary(dir: PathBuf) -> io::Result<i32> {
    let cfg = Settings::new(dir)?;
    canary::check(&cfg).await
}
