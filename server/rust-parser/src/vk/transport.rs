use super::{Bot, Reply};
use reqwest::{Client, RequestBuilder, Url};
use serde_json::Value;
use std::{io, path::PathBuf, time::Duration};
use tokio::{
    signal::unix::{SignalKind, signal},
    time::sleep,
};

struct Api {
    client: Client,
    endpoint: String,
    token: String,
    group: String,
    random_id: i32,
}

struct Poll {
    url: Url,
    key: String,
    ts: String,
}

// Никаких URL, ответов VK и сетевых исключений в журнале. Они могут содержать ключи.
#[derive(Debug, PartialEq)]
enum Failure {
    Connect,
    Network,
    Status(u16),
    Vk(i64),
    Invalid,
    Expired,
}

impl Failure {
    fn retry_send(&self) -> bool {
        matches!(
            self,
            Self::Connect | Self::Status(429 | 500..=599) | Self::Vk(6)
        )
    }
}

fn ts(value: &Value) -> Result<String, Failure> {
    match value {
        Value::String(s) if !s.is_empty() => Ok(s.clone()),
        Value::Number(n) if n.is_i64() || n.is_u64() => Ok(n.to_string()),
        _ => Err(Failure::Invalid),
    }
}

impl Poll {
    fn from_response(data: &Value) -> Result<Self, Failure> {
        let string = |key: &str| {
            data[key]
                .as_str()
                .filter(|s| !s.is_empty())
                .ok_or(Failure::Invalid)
        };
        Ok(Self {
            url: Url::parse(string("server")?).map_err(|_| Failure::Invalid)?,
            key: string("key")?.to_owned(),
            ts: ts(&data["ts"])?,
        })
    }

    fn advance(&mut self, mut data: Value) -> Result<Vec<Value>, Failure> {
        match data.get("failed") {
            None => {}
            Some(v) if *v == 0 => {}
            Some(v) if *v == 1 => {
                self.ts = ts(&data["ts"])?;
                eprintln!("бот ВК: Long Poll пропустил устаревшие события");
                return Ok(vec![]);
            }
            Some(_) => return Err(Failure::Expired),
        }
        let updates = match data.get_mut("updates") {
            Some(Value::Array(rows)) => std::mem::take(rows),
            None => vec![],
            _ => return Err(Failure::Invalid),
        };
        self.ts = ts(&data["ts"])?;
        Ok(updates)
    }
}

async fn request(req: RequestBuilder) -> Result<Value, Failure> {
    let mut res = req.send().await.map_err(|e| {
        if e.is_connect() {
            Failure::Connect
        } else {
            Failure::Network
        }
    })?;
    if !res.status().is_success() {
        return Err(Failure::Status(res.status().as_u16()));
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = res.chunk().await.map_err(|_| Failure::Network)? {
        if bytes.len() + chunk.len() > 8 * 1024 * 1024 {
            return Err(Failure::Invalid);
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes).map_err(|_| Failure::Invalid)
}

impl Api {
    async fn call(&self, method: &str, mut params: Vec<(&str, &str)>) -> Result<Value, Failure> {
        params.extend([("v", "5.199"), ("access_token", self.token.as_str())]);
        let mut data = request(
            self.client
                .post(format!("{}/{method}", self.endpoint))
                .form(&params),
        )
        .await?;
        if let Some(error) = data.get("error") {
            return Err(error["error_code"]
                .as_i64()
                .map_or(Failure::Invalid, Failure::Vk));
        }
        data.get_mut("response")
            .map(Value::take)
            .ok_or(Failure::Invalid)
    }

    async fn send(&mut self, peer: i64, reply: Reply) -> Result<(), Failure> {
        // Один и тот же random_id при повторе, чтобы VK не прислал ответ дважды.
        self.random_id = self.random_id.checked_add(1).unwrap_or(1);
        let id = self.random_id.to_string();
        let peer = peer.to_string();
        let keyboard = reply.keyboard.map(|k| k.to_string());
        let mut fields = vec![
            ("peer_id", peer.as_str()),
            ("message", &reply.text),
            ("random_id", &id),
        ];
        if let Some(keys) = &keyboard {
            fields.push(("keyboard", keys));
        }
        let result = match self.call("messages.send", fields.clone()).await {
            Err(e) if e.retry_send() => {
                sleep(Duration::from_secs(1)).await;
                self.call("messages.send", fields).await?
            }
            other => other?,
        };
        if result.as_u64().unwrap_or(0) == 0 {
            return Err(Failure::Invalid);
        }
        Ok(())
    }

    async fn step(&mut self, bot: &mut Bot, session: &mut Option<Poll>) -> Result<(), Failure> {
        bot.expire();
        if session.is_none() {
            let info = self
                .call("groups.getLongPollServer", vec![("group_id", &self.group)])
                .await?;
            *session = Some(Poll::from_response(&info)?);
        }
        let poll = session.as_mut().unwrap();
        let req = self.client.get(poll.url.clone()).query(&[
            ("act", "a_check"),
            ("key", poll.key.as_str()),
            ("ts", &poll.ts),
            ("wait", "25"),
            ("mode", "2"),
            ("version", "3"),
        ]);
        let data = request(req).await?;
        let updates = match poll.advance(data) {
            Err(Failure::Expired) => {
                *session = None;
                return Err(Failure::Expired);
            }
            result => result?,
        };
        if !updates.is_empty() {
            eprintln!("бот ВК: событий Long Poll {}", updates.len());
        }
        for update in updates {
            if let Some((peer, reply)) = bot.handle(&update, crate::service::utc()) {
                match self.send(peer, reply).await {
                    Ok(()) => eprintln!("бот ВК: messages.send подтвердил отправку"),
                    Err(error) => eprintln!("бот ВК: messages.send {error:?}"),
                }
            }
        }
        Ok(())
    }

    async fn listen(&mut self, bot: &mut Bot) {
        let mut session = None;
        let mut backoff = 5;
        loop {
            let new_session = session.is_none();
            match self.step(bot, &mut session).await {
                Ok(()) => {
                    if new_session {
                        eprintln!("бот ВК: Long Poll отвечает");
                    }
                    backoff = 5;
                }
                Err(error) => {
                    eprintln!("бот ВК: Long Poll {error:?}");
                    sleep(Duration::from_secs(backoff)).await;
                    backoff = (backoff * 2).min(30);
                }
            }
        }
    }
}

#[tokio::main(flavor = "current_thread")]
pub(crate) async fn run(dir: PathBuf) -> io::Result<()> {
    let var = |name: &str| {
        std::env::var(format!("WHENSCLASS_{name}"))
            .ok()
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty())
    };
    let Some(token) = var("VK_TOKEN") else {
        return Ok(());
    };
    let group = var("VK_GROUP_ID").unwrap_or_else(|| "243323133".into());
    if group.parse::<u64>().unwrap_or_default() == 0 {
        return Err(io::Error::other("неверный VK_GROUP_ID"));
    }
    let timeout = var("HTTP_TIMEOUT")
        .unwrap_or_else(|| "60".into())
        .parse()
        .ok()
        .and_then(|v| Duration::try_from_secs_f64(v).ok())
        .filter(|t| !t.is_zero())
        .ok_or_else(|| io::Error::other("неверный HTTP_TIMEOUT"))?;
    let client = crate::fetch::client_builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .user_agent(
            var("USER_AGENT")
                .unwrap_or_else(|| "WhensClass/0.1 (NGOK schedule widget; student project)".into()),
        )
        .timeout(timeout)
        .build()
        .map_err(|_| io::Error::other("не удалось запустить клиент ВК"))?;
    let mut bot = Bot::new(dir)?;
    let mut api = Api {
        client,
        endpoint: "https://api.vk.com/method".into(),
        group,
        token,
        random_id: (crate::service::utc().timestamp_millis() % i64::from(i32::MAX)) as i32,
    };
    let mut terminate = signal(SignalKind::terminate())?;
    tokio::select! {
        _=terminate.recv()=>Ok(()),
        result=tokio::signal::ctrl_c()=>result,
        _=api.listen(&mut bot)=>Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        Router,
        body::Bytes,
        extract::Query,
        http::StatusCode,
        response::IntoResponse,
        routing::{get, post},
    };
    use serde_json::json;
    use std::{
        collections::HashMap,
        sync::{Arc, Mutex},
    };

    #[test]
    fn cursor_moves_only_on_valid_responses() {
        for ts in [json!(""), json!(null), json!(false), json!([])] {
            assert!(
                Poll::from_response(
                    &json!({"server":"https://example.invalid","key":"key","ts":ts})
                )
                .is_err()
            );
        }
        let mut poll =
            Poll::from_response(&json!({"server":"https://example.invalid","key":"key","ts":0}))
                .unwrap();
        for bad in [json!({"failed":1}), json!({"ts":2,"updates":{}}), json!({})] {
            assert_eq!(poll.advance(bad), Err(Failure::Invalid));
            assert_eq!(poll.ts, "0");
        }
        assert!(
            poll.advance(json!({"failed":1,"ts":"new"}))
                .unwrap()
                .is_empty()
        );
        assert_eq!(poll.ts, "new");
        for code in [2, 3] {
            assert_eq!(poll.advance(json!({"failed":code})), Err(Failure::Expired));
        }
    }

    #[test]
    fn only_transient_send_errors_are_retried() {
        for code in [
            Failure::Connect,
            Failure::Status(429),
            Failure::Status(502),
            Failure::Vk(6),
        ] {
            assert!(code.retry_send());
        }
        for code in [
            Failure::Network,
            Failure::Status(400),
            Failure::Vk(5),
            Failure::Invalid,
        ] {
            assert!(!code.retry_send());
        }
    }

    fn form(body: &Bytes) -> HashMap<String, String> {
        url::form_urlencoded::parse(body).into_owned().collect()
    }

    #[tokio::test]
    async fn local_poll_retries_the_same_reply_and_renews_a_lost_session() {
        let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", socket.local_addr().unwrap());
        let url = format!("{base}/poll");
        let sent = Arc::new(Mutex::new(Vec::new()));
        let calls = sent.clone();
        let open = post(move |body: Bytes| async move {
            let fields = form(&body);
            assert_eq!(fields["access_token"], "local");
            assert_eq!(fields["group_id"], "17");
            assert_eq!(fields["v"], "5.199");
            json!({"response":{"server":url,"key":"test","ts":1}}).to_string()
        });
        let poll = get(|Query(q): Query<HashMap<String, String>>| async move {
            assert_eq!(q["key"], "test");
            assert_eq!(q["act"], "a_check");
            assert_eq!(q["wait"], "25");
            assert!(!q.contains_key("access_token"));
            match q["ts"].as_str() {
                "1" => json!({"ts":"2","updates":[
                    null,{"type":"message_new","object":{"message":{"from_id":-2,"text":"x"}}},
                    {"type":"message_new","object":{"message":{"from_id":42,"peer_id":88,"text":"тест"}}},
                    {"type":"message_new","object":{"message":{"from_id":43,"text":"ещё"}}}
                ]}).to_string().into_response(),
                "2" => json!({"failed":2}).to_string().into_response(),
                _ => StatusCode::BAD_GATEWAY.into_response(),
            }
        });
        let send = post(move |body: Bytes| {
            let calls = calls.clone();
            async move {
                let mut sent = calls.lock().unwrap();
                sent.push(form(&body));
                match sent.len() {
                    1 => json!({"error":{"error_code":6}}),
                    2 => json!({"error":{"error_code":6,"error_msg":"private"}}),
                    _ => json!({"response":1}),
                }
                .to_string()
            }
        });
        let server = Router::new()
            .route("/groups.getLongPollServer", open)
            .route("/poll", poll)
            .route("/messages.send", send);
        let server = tokio::spawn(async move { axum::serve(socket, server).await.unwrap() });
        let mut api = Api {
            client: crate::fetch::client_builder()
                .no_proxy()
                .timeout(Duration::from_secs(3))
                .build()
                .unwrap(),
            endpoint: base,
            token: "local".into(),
            group: "17".into(),
            random_id: i32::MAX,
        };
        let dir = tempfile::tempdir().unwrap();
        let mut bot = Bot::new(dir.path().into()).unwrap();
        let mut session = None;
        api.step(&mut bot, &mut session).await.unwrap();
        {
            let sent = sent.lock().unwrap();
            assert_eq!(sent.len(), 3);
            assert_eq!(sent[0], sent[1]);
            assert_eq!(sent[0]["peer_id"], "42");
            assert_eq!(sent[0]["message"], "Расписание ещё не загружено.");
            assert_eq!(sent[0]["random_id"], "1");
            assert_eq!(sent[2]["peer_id"], "43");
            assert_eq!(sent[2]["random_id"], "2");
        }
        assert_eq!(
            api.step(&mut bot, &mut session).await,
            Err(Failure::Expired)
        );
        assert!(session.is_none());
        crate::service::write_json(
            dir.path(),
            "snapshot.json",
            &json!({
                "generated":"2027-01-18T00:00:00Z",
                "snapshot":{"groups":[{"id":"test","name":"ТЕСТ","column":1}],
                    "dates":["2027-01-18"],"schedule":{}}
            }),
        )
        .unwrap();
        api.step(&mut bot, &mut session).await.unwrap();
        {
            let sent = sent.lock().unwrap();
            assert_eq!(sent.len(), 5);
            let keys: Value = serde_json::from_str(&sent[3]["keyboard"]).unwrap();
            let payload = keys["buttons"][0][1]["action"]["payload"].as_str().unwrap();
            assert_eq!(
                serde_json::from_str::<Value>(payload).unwrap(),
                json!({"group":"test","view":"tomorrow"})
            );
        }
        session.as_mut().unwrap().ts = "3".into();
        assert_eq!(
            api.step(&mut bot, &mut session).await,
            Err(Failure::Status(502))
        );
        assert_eq!(session.unwrap().ts, "3");
        server.abort();
    }
}
