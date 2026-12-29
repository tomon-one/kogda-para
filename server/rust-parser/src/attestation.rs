use crate::http::Config;
use axum::{
    Json,
    body::{Body, to_bytes},
    extract::{Request, State},
    http::{StatusCode as Code, header},
    response::{IntoResponse, Response},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use p256::pkcs8::{DecodePublicKey, EncodePublicKey};
use serde::Deserialize;
use serde_json::json;
use std::{
    collections::HashMap,
    env,
    path::Path,
    process::Stdio,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    process::{Child, Command},
    sync::Semaphore,
    time::timeout,
};

const MAX_PENDING: usize = 1024;
const TTL: Duration = Duration::from_secs(90);
const MAX_BODY: usize = 24 * 1024;

pub(crate) struct Verifier {
    executable: String,
    signer: String,
    main: bool,
    pending: Mutex<HashMap<String, (Instant, String)>>,
    slots: Semaphore,
    worker: tokio::sync::Mutex<Option<Child>>,
}

#[derive(Deserialize)]
struct Submitted {
    package: String,
    challenge: String,
    chain: Vec<String>,
    signature: String,
}

impl Verifier {
    pub fn from_env() -> Option<Self> {
        let executable = env::var("WHENSCLASS_ATTESTATION_VERIFIER").ok()?;
        let signer = env::var("WHENSCLASS_ATTESTATION_SIGNER_SHA256").ok()?;
        if !Path::new(&executable).is_absolute() || !crate::re!(r"^[a-f0-9]{64}$").is_match(&signer)
        {
            return None;
        }
        Some(Self {
            executable,
            signer,
            main: env::var("WHENSCLASS_ATTESTATION_MAIN").as_deref() == Ok("1"),
            pending: Mutex::default(),
            slots: Semaphore::new(2),
            worker: tokio::sync::Mutex::new(None),
        })
    }

    fn issue(&self, now: Instant) -> Result<(String, String), Code> {
        let mut pending = self.pending.lock().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        pending.retain(|_, (until, _)| *until > now);
        if pending.len() >= MAX_PENDING {
            return Err(Code::TOO_MANY_REQUESTS);
        }
        let mut random = [0; 64];
        getrandom::fill(&mut random).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        let nonce = STANDARD.encode(&random[..32]);
        let proof = STANDARD.encode(&random[32..]);
        pending.insert(nonce.clone(), (now + TTL, proof.clone()));
        Ok((nonce, proof))
    }

    // Одноразовый запрос забирается до запуска верификатора, включая отказ и таймаут.
    fn consume(&self, nonce: &str, now: Instant) -> Result<String, Code> {
        self.pending
            .lock()
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?
            .remove(nonce)
            .filter(|(until, _)| *until > now)
            .map(|(_, proof)| proof)
            .ok_or(Code::FORBIDDEN)
    }

    async fn verify(&self, request: Submitted) -> Result<String, Code> {
        if !matches!(
            request.package.as_str(),
            "ru.whensclass" | "ru.whensclass.tested"
        ) || request.challenge.len() != 44
            || !(2..=8).contains(&request.chain.len())
        {
            return Err(Code::BAD_REQUEST);
        }
        if !self.main && request.package == "ru.whensclass" {
            return Err(Code::FORBIDDEN);
        }
        for part in request.chain.iter().chain([&request.signature]) {
            if part.is_empty() || STANDARD.decode(part).is_err() {
                return Err(Code::BAD_REQUEST);
            }
        }
        let _slot = self
            .slots
            .try_acquire()
            .map_err(|_| Code::TOO_MANY_REQUESTS)?;
        // Две JVM вместе с API не помещаются в 192 МиБ. В очереди только один запрос.
        let mut worker = timeout(Duration::from_secs(3), self.worker.lock())
            .await
            .map_err(|_| Code::TOO_MANY_REQUESTS)?;
        let proof = self.consume(&request.challenge, Instant::now())?;
        // При отмене запроса процесс уничтожится вместе с непрочитанным ответом.
        let mut child = match worker.take() {
            Some(child) => child,
            None => self.spawn()?,
        };
        if child
            .try_wait()
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?
            .is_some()
        {
            child = self.spawn()?;
        }
        let result = timeout(
            Duration::from_secs(8),
            exchange(&mut child, &request, &proof),
        )
        .await
        .unwrap_or(Err(Code::SERVICE_UNAVAILABLE));
        if result.is_ok() || result == Err(Code::FORBIDDEN) {
            *worker = Some(child);
        } else {
            let _ = child.kill().await;
        }
        result
    }

    fn spawn(&self) -> Result<Child, Code> {
        Command::new(&self.executable)
            .arg("--worker")
            .arg(&self.signer)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .map_err(|_| Code::SERVICE_UNAVAILABLE)
    }
}

async fn exchange(child: &mut Child, request: &Submitted, proof: &str) -> Result<String, Code> {
    // Поля — проверенное имя пакета и Base64. Один запрос и один ответ на строку.
    let line = format!(
        "{} {} {} {} {}\n",
        request.package,
        request.challenge,
        proof,
        request.signature,
        request.chain.join(" ")
    );
    let unavailable = Code::SERVICE_UNAVAILABLE;
    child
        .stdin
        .as_mut()
        .ok_or(unavailable)?
        .write_all(line.as_bytes())
        .await
        .map_err(|_| unavailable)?;
    let mut reply = String::new();
    let output = child.stdout.as_mut().ok_or(unavailable)?;
    BufReader::new(output.take(180))
        .read_line(&mut reply)
        .await
        .map_err(|_| unavailable)?;
    let value = reply
        .strip_suffix('\n')
        .and_then(|line| line.strip_prefix(&request.challenge))
        .and_then(|tail| tail.strip_prefix(' '))
        .ok_or(unavailable)?;
    if value == "deny" {
        return Err(Code::FORBIDDEN);
    }
    let der = STANDARD.decode(value).map_err(|_| unavailable)?;
    let key = p256::PublicKey::from_public_key_der(&der).map_err(|_| unavailable)?;
    let spki = key.to_public_key_der().map_err(|_| unavailable)?;
    Ok(STANDARD.encode(spki.as_bytes()))
}

fn empty(code: Code) -> Response {
    Response::builder()
        .status(code)
        .header(header::CACHE_CONTROL, "no-store")
        .body(Body::empty())
        .unwrap()
}

pub(crate) async fn challenge(State(config): State<Arc<Config>>) -> Response {
    let Some(verifier) = &config.verifier else {
        return empty(Code::NOT_FOUND);
    };
    match verifier.issue(Instant::now()) {
        Ok((challenge, proof)) => (
            [(header::CACHE_CONTROL, "no-store")],
            Json(json!({"challenge":challenge,"proof":proof})),
        )
            .into_response(),
        Err(code) => empty(code),
    }
}

pub(crate) async fn complete(State(config): State<Arc<Config>>, request: Request) -> Response {
    let Some(verifier) = &config.verifier else {
        return empty(Code::NOT_FOUND);
    };
    let Ok(data) = to_bytes(request.into_body(), MAX_BODY).await else {
        return empty(Code::PAYLOAD_TOO_LARGE);
    };
    let Ok(submitted) = serde_json::from_slice(&data) else {
        return empty(Code::BAD_REQUEST);
    };
    let public_key = match verifier.verify(submitted).await {
        Ok(key) => key,
        Err(code) => return empty(code),
    };
    let mut response = empty(Code::NO_CONTENT);
    response
        .headers_mut()
        .insert("X-WhensClass-Verified", public_key.parse().unwrap());
    response
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expired_or_used_challenge_is_rejected() {
        let verifier = Verifier {
            executable: String::new(),
            signer: String::new(),
            main: false,
            pending: Mutex::default(),
            slots: Semaphore::new(2),
            worker: tokio::sync::Mutex::new(None),
        };
        let now = Instant::now();
        let (used, proof) = verifier.issue(now).unwrap();
        assert_eq!(verifier.consume(&used, now), Ok(proof));
        assert_eq!(verifier.consume(&used, now), Err(Code::FORBIDDEN));
        let (expired, _) = verifier.issue(now).unwrap();
        assert_eq!(verifier.consume(&expired, now + TTL), Err(Code::FORBIDDEN));
        for _ in 0..MAX_PENDING {
            verifier.issue(now).unwrap();
        }
        assert_eq!(verifier.issue(now), Err(Code::TOO_MANY_REQUESTS));
        assert!(verifier.issue(now + TTL).is_ok());
    }
}
