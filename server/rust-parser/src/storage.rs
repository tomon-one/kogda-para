use crate::Snapshot;
use chrono::{DateTime, Utc};
use flate2::{Compression, write::GzEncoder};
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, File},
    io::{self, BufRead, BufWriter, Write},
    path::{Path, PathBuf},
    time::Duration,
};
use tempfile::NamedTempFile;

#[derive(Serialize, Deserialize)]
pub(crate) struct Stored {
    pub(crate) generated: DateTime<Utc>,
    pub(crate) snapshot: Snapshot,
}

pub(crate) fn replace(
    path: &Path,
    write: impl FnOnce(&mut dyn Write) -> io::Result<()>,
) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| io::Error::other("нет каталога состояния"))?;
    let mut tmp = NamedTempFile::new_in(dir)?;
    {
        let mut out = BufWriter::new(&mut tmp);
        write(&mut out)?;
        out.flush()?;
    }
    tmp.as_file().sync_all()?;
    tmp.persist(path)?;
    // Имя уже заменено. Ошибка здесь не должна оставить в памяти прежний снимок.
    if let Err(e) = File::open(dir).and_then(|f| f.sync_all()) {
        eprintln!("не удалось синхронизировать каталог состояния: {e}");
    }
    Ok(())
}

pub(crate) fn validate(bytes: &[u8]) -> io::Result<()> {
    let data: Stored = serde_json::from_slice(bytes)?;
    if data.snapshot.groups.is_empty() || data.snapshot.dates.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "нет групп или дат",
        ));
    }
    if data.snapshot.sheet_title.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "нет названия листа",
        ));
    }
    if data
        .snapshot
        .unread_since
        .is_some_and(|s| s.parse::<DateTime<Utc>>().is_err())
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "неверное время непрочитанного дня",
        ));
    }
    Ok(())
}

pub(crate) fn publish(dir: &Path, bytes: &[u8]) -> io::Result<()> {
    validate(bytes)?;
    fs::create_dir_all(dir)?;
    let path = dir.join("snapshot.json");
    // После восстановления из резерва основной файл ещё может быть повреждён.
    match fs::read(&path) {
        Ok(previous) if validate(&previous).is_ok() => {
            if let Err(e) = replace(&dir.join("snapshot.prev.json"), |out| {
                out.write_all(&previous)
            }) {
                eprintln!("не смог сохранить предыдущий снимок: {e}");
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        _ => eprintln!("основной снимок не прочитан, оставляю резервный"),
    }
    replace(&path, |out| out.write_all(bytes))
}

#[derive(Deserialize)]
struct Archive {
    size: u64,
    gid: String,
    digest: String,
    stamp: String,
    rejected: Option<String>,
}

fn archive_dir(dir: &Path) -> io::Result<()> {
    match fs::create_dir(dir) {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists && dir.symlink_metadata()?.is_dir() => {
            Ok(())
        }
        result => result,
    }
}

pub(crate) fn archive(dir: &Path, mut input: impl BufRead) -> io::Result<Option<PathBuf>> {
    let mut header = String::new();
    input.read_line(&mut header)?;
    let info: Archive = serde_json::from_str(&header)?;
    let gid = Path::new(&info.gid);
    if gid.file_name() != Some(gid.as_os_str())
        || info.digest.len() < 8
        || !info.digest.bytes().all(|c| c.is_ascii_hexdigit())
        || chrono::NaiveDateTime::parse_from_str(&info.stamp, "%Y-%m-%d-%H%M").is_err()
    {
        return Err(io::Error::other("неверное имя выгрузки"));
    }
    let root = dir.join("history");
    let folder = root.join(gid);
    fs::create_dir_all(dir)?;
    archive_dir(&root)?;
    archive_dir(&folder)?;
    // У одной версии могут быть и отказ, и успешный повтор.
    let suffix = if info.rejected.is_some() {
        "-rejected"
    } else {
        ""
    };
    let tail = format!("-{}{suffix}", &info.digest[..8]);
    let ending = format!("{tail}.csv.gz");
    for item in fs::read_dir(&folder)? {
        let item = item?;
        if item.file_type()?.is_file() && item.file_name().to_string_lossy().ends_with(&ending) {
            return Ok(None);
        }
    }
    let path = folder.join(format!("{}{ending}", info.stamp));
    let note = folder.join(format!("{}{tail}.txt", info.stamp));
    if let Some(reason) = &info.rejected {
        replace(&note, |out| writeln!(out, "{reason}"))?;
    }
    let result = replace(&path, |out| {
        let mut gz = GzEncoder::new(out, Compression::new(8));
        if io::copy(&mut input, &mut gz)? != info.size {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "неполная выгрузка",
            ));
        }
        gz.finish()?;
        Ok(())
    });
    if let Err(e) = result {
        if info.rejected.is_some() {
            let _ = fs::remove_file(note);
        }
        return Err(e);
    }
    prune(&root);
    Ok(Some(path))
}

fn prune(root: &Path) {
    let keep = Duration::from_secs(90 * 86400);
    let Ok(folders) = fs::read_dir(root) else {
        return;
    };
    for folder in folders.flatten() {
        if !folder.file_type().is_ok_and(|t| t.is_dir()) {
            continue;
        }
        let Ok(entries) = fs::read_dir(folder.path()) else {
            continue;
        };
        for item in entries.flatten() {
            if !crate::re!(r"^\d{4}-\d\d-\d\d-\d{4}-[a-fA-F0-9]{8}(?:-rejected)?\.(?:csv\.gz|txt)$")
                .is_match(&item.file_name().to_string_lossy())
            {
                continue;
            }
            let Ok(meta) = item.metadata() else { continue };
            if meta.is_file()
                && meta
                    .modified()
                    .ok()
                    .and_then(|t| t.elapsed().ok())
                    .is_some_and(|age| age > keep)
            {
                let _ = fs::remove_file(item.path());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn truncated_csv_cannot_suppress_a_retry() {
        let dir = tempfile::tempdir().unwrap();
        let mut input = br#"{"gid":"42","digest":"abcdef0123","stamp":"2026-12-22-1010","rejected":"missing","size":5}"#.to_vec();
        input.extend_from_slice(b"\nab");
        assert!(archive(dir.path(), &input[..]).is_err());
        assert_eq!(
            fs::read_dir(dir.path().join("history/42")).unwrap().count(),
            0
        );

        input.extend_from_slice(b"cde");
        let path = archive(dir.path(), &input[..]).unwrap().unwrap();
        let mut gzip = flate2::read::GzDecoder::new(File::open(path).unwrap());
        let mut restored = Vec::new();
        io::copy(&mut gzip, &mut restored).unwrap();
        assert_eq!(restored, b"abcde");
        assert!(archive(dir.path(), &input[..]).unwrap().is_none());
    }

    #[test]
    fn interrupted_write_keeps_the_only_copy() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("snapshot.json");
        fs::write(&path, b"before").unwrap();
        let result = replace(&path, |out| {
            out.write_all(b"partial")?;
            Err(io::Error::from(io::ErrorKind::StorageFull))
        });
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::StorageFull);
        assert_eq!(fs::read(path).unwrap(), b"before");
        assert_eq!(dir.path().read_dir().unwrap().count(), 1);
    }

    #[test]
    fn invalid_input_does_not_rotate_files() {
        let dir = tempfile::tempdir().unwrap();
        let old = dir.path().join("snapshot.prev.json");
        let main = dir.path().join("snapshot.json");
        let empty = br#"{"generated":"2026-09-10T00:00:00Z","snapshot":{"sheet_title":"test","groups":[],"dates":[],"schedule":{}}}"#;
        let valid = br#"{"generated":"2026-09-10T00:00:00Z","snapshot":{"sheet_title":"test","groups":[{"id":"a","name":"A","column":2}],"dates":["2026-09-10"],"schedule":{}}}"#;
        fs::write(&old, b"old").unwrap();
        fs::write(&main, empty).unwrap();
        assert!(publish(dir.path(), empty).is_err());
        publish(dir.path(), valid).unwrap();
        assert!(
            publish(
                dir.path(),
                br#"{"generated":"2026-09-11T00:00:00Z","snapshot":{}}"#
            )
            .is_err()
        );
        assert_eq!(fs::read(old).unwrap(), b"old");
        assert_eq!(fs::read(main).unwrap(), valid);
    }
}
