use super::{Issue, Job, Settings, TIMETABLE, book, lock, now, source::Turn};
use crate::{alerts, window::Decision};
use chrono::{Datelike, Weekday};
use std::{io, process::Stdio, time::Duration};
use tokio::{io::AsyncWriteExt, time::Instant};

async fn certificate(cfg: &Settings) {
    let domain = std::env::var("WHENSCLASS_DOMAIN").unwrap_or_else(|_| "kogda-para-nsk.ru".into());
    let Ok(client) = crate::fetch::client_builder()
        .https_only(true)
        .tls_info(true)
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
    else {
        return;
    };
    let response = match client.head(format!("https://{domain}/")).send().await {
        Ok(r) => r,
        Err(e) => {
            if !e.is_timeout() {
                alerts::notify(
                    &cfg.dir,
                    "canary-cert-bad",
                    "Не удалось проверить HTTPS сайта. Проверьте доступность и сертификат.",
                    false,
                )
                .await;
            }
            return;
        }
    };
    let Some(der) = response
        .extensions()
        .get::<reqwest::tls::TlsInfo>()
        .and_then(|tls| tls.peer_certificate())
    else {
        return;
    };
    let check = async {
        let mut child = tokio::process::Command::new("/usr/bin/openssl")
            .args(["x509", "-inform", "DER", "-noout", "-checkend", "1209600"])
            .kill_on_drop(true)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .spawn()?;
        child.stdin.take().unwrap().write_all(der).await?;
        child.wait().await
    };
    match tokio::time::timeout(Duration::from_secs(5), check).await {
        Ok(Ok(s)) if s.success() => {}
        Ok(Ok(_)) => {
            alerts::notify(
                &cfg.dir,
                "canary-cert",
                "До окончания сертификата сайта меньше двух недель.",
                false,
            )
            .await;
        }
        _ => eprintln!("не удалось проверить срок сертификата через openssl"),
    }
}

pub(super) async fn sheet(turn: &mut Turn<'_>) -> Result<i32, Issue> {
    let mut job = Job::open(turn.cfg);
    let data = job.source.load(turn, true, &[], None).await?;
    let result = job.evaluate(turn, &data, false).await?;
    if let Decision::Rejected { error, .. } = result.decision {
        return Err(Issue::Format(error.message));
    }
    let snapshot = result.snapshot.ok_or(Issue::Missing)?;
    let first = *snapshot.dates.first().ok_or(Issue::Missing)?;
    let last = *snapshot.dates.last().ok_or(Issue::Missing)?;
    let day = turn.day;
    if TIMETABLE.winter_break(day) {
        return Ok(0);
    }
    if TIMETABLE.possible_break(day, last) {
        alerts::notify(
            &turn.cfg.dir,
            "canary-holiday",
            &format!("Лист закончился {last}, нового нет больше недели. Возможно, каникулы."),
            false,
        )
        .await;
    } else if !(first..=last).contains(&day) && day.weekday() != Weekday::Sun {
        alerts::notify(
            &turn.cfg.dir,
            "canary-coverage",
            &format!("Сегодняшний день {day} вне листа {first}–{last}."),
            false,
        )
        .await;
        return Ok(1);
    } else {
        alerts::forget(&turn.cfg.dir, "canary-holiday");
    }
    Ok(0)
}

pub(super) async fn check(cfg: &Settings) -> io::Result<i32> {
    if cfg.freeze {
        return Ok(0);
    }
    certificate(cfg).await;
    let Some(_slot) = lock(&cfg.dir, "refresh.lock")? else {
        return Ok(0);
    };
    let mut book = book(&cfg.dir)?;
    if book.paused() {
        return Ok(0);
    }
    let mut turn = Turn {
        cfg,
        day: now().date_naive(),
        deadline: Instant::now() + Duration::from_secs(120),
        book: &mut book,
        tabs: None,
        canary: true,
    };
    match sheet(&mut turn).await {
        Ok(code) => Ok(code),
        Err(e) => {
            let (kind, message) = e.message();
            alerts::notify(&cfg.dir, &format!("canary-{kind}"), &message, false).await;
            Err(io::Error::other(message))
        }
    }
}
