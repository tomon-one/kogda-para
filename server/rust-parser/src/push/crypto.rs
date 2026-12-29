use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use p256::ecdsa::{Signature, SigningKey, signature::Signer};
use ring::{aead, agreement, hkdf, rand::SystemRandom};
use serde_json::{Value, json};
use std::collections::HashMap;

struct Length(usize);
impl hkdf::KeyType for Length {
    fn len(&self) -> usize {
        self.0
    }
}

fn derive<const N: usize>(salt: &[u8], key: &[u8], info: &[u8]) -> Option<[u8; N]> {
    let mut out = [0; N];
    hkdf::Salt::new(hkdf::HKDF_SHA256, salt)
        .extract(key)
        .expand(&[info], Length(N))
        .ok()?
        .fill(&mut out)
        .ok()?;
    Some(out)
}

// RFC 8291. Для каждого сообщения отдельные ключ ECDH и соль, одна запись aes128gcm.
pub(super) fn encrypt(sub: &Value, data: &[u8]) -> Option<Vec<u8>> {
    if data.len() > 3993 {
        return None;
    }
    let point = B64
        .decode(sub["p256dh"].as_str()?.trim_end_matches('='))
        .ok()?;
    let auth = B64
        .decode(sub["auth"].as_str()?.trim_end_matches('='))
        .ok()?;
    if auth.len() != 16 || point.len() != 65 {
        return None;
    }
    let ephemeral =
        agreement::EphemeralPrivateKey::generate(&agreement::ECDH_P256, &SystemRandom::new())
            .ok()?;
    let public = ephemeral.compute_public_key().ok()?;
    let mut salt = [0u8; 16];
    getrandom::fill(&mut salt).ok()?;
    let peer = agreement::UnparsedPublicKey::new(&agreement::ECDH_P256, &point);
    agreement::agree_ephemeral(ephemeral, &peer, |shared| {
        seal(data, &point, &auth, public.as_ref(), shared, &salt)
    })
    .ok()?
}

fn seal(
    data: &[u8],
    point: &[u8],
    auth: &[u8],
    public: &[u8],
    shared: &[u8],
    salt: &[u8],
) -> Option<Vec<u8>> {
    let info = [&b"WebPush: info\0"[..], point, public].concat();
    let ikm = derive::<32>(auth, shared, &info)?;
    let cek = derive::<16>(salt, &ikm, b"Content-Encoding: aes128gcm\0")?;
    let nonce = derive::<12>(salt, &ikm, b"Content-Encoding: nonce\0")?;
    let key = aead::LessSafeKey::new(aead::UnboundKey::new(&aead::AES_128_GCM, &cek).ok()?);
    let mut record = data.to_vec();
    record.push(2);
    key.seal_in_place_append_tag(
        aead::Nonce::assume_unique_for_key(nonce),
        aead::Aad::empty(),
        &mut record,
    )
    .ok()?;
    Some([salt, &4096u32.to_be_bytes(), &[65u8], public, &record].concat())
}

pub(super) struct Vapid {
    key: SigningKey,
    tokens: HashMap<String, (i64, String)>,
}
impl Vapid {
    pub(super) fn new(key: p256::SecretKey) -> Self {
        Self {
            key: key.into(),
            tokens: HashMap::new(),
        }
    }
    pub(super) fn header(&mut self, audience: &str, now: i64) -> String {
        if let Some((expires, token)) = self.tokens.get(audience)
            && expires - now > 3600
            && expires - now <= 43200
        {
            return token.clone();
        }
        let expires = now + 43200;
        let claims = json!({"aud":audience,"exp":expires,"sub":super::messages::origin()});
        let header = B64.encode(br#"{"typ":"JWT","alg":"ES256"}"#);
        let unsigned = format!("{header}.{}", B64.encode(claims.to_string()));
        let signature: Signature = self.key.sign(unsigned.as_bytes());
        let public = self.key.verifying_key().to_encoded_point(false);
        let token = format!(
            "vapid t={unsigned}.{}, k={}",
            B64.encode(signature.to_bytes()),
            B64.encode(public)
        );
        if self.tokens.len() >= 1000 {
            self.tokens.clear();
        }
        self.tokens
            .insert(audience.to_owned(), (expires, token.clone()));
        token
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use p256::ecdsa::signature::Verifier;
    #[test]
    fn rfc8291_appendix_a() {
        let decode = |s| B64.decode(s).unwrap();
        let body = decode(
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
        );
        let actual=seal(
            b"When I grow up, I want to be a watermelon",
            &decode("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
            &decode("BTBZMqHH6r4Tts7J_aSIgg"),
            &body[21..86],
            &decode("kyrL1jIIOHEzg3sM2ZWRHDRB62YACZhhSlknJ672kSs"),
            &decode("DGv6ra1nlYgDCS1FRnbzlw"),
        ).unwrap();
        assert_eq!(actual, body);
    }

    #[test]
    fn encrypted_record_is_readable_only_with_the_subscription_keys() {
        let client =
            agreement::EphemeralPrivateKey::generate(&agreement::ECDH_P256, &SystemRandom::new())
                .unwrap();
        let receiver = client.compute_public_key().unwrap();
        let auth = [7; 16];
        let sub = json!({"auth":B64.encode(auth),"p256dh":B64.encode(&receiver)});
        let clear = "Ссылка на экзамен".as_bytes();
        let mut bytes = encrypt(&sub, clear).unwrap();
        assert_eq!(&bytes[16..21], &[0, 0, 16, 0, 65]);
        let (header, record) = bytes.split_at_mut(86);
        let server = &header[21..];
        let peer = agreement::UnparsedPublicKey::new(&agreement::ECDH_P256, server);
        let info = [&b"WebPush: info\0"[..], receiver.as_ref(), server].concat();
        let ikm = agreement::agree_ephemeral(client, &peer, |secret| {
            derive::<32>(&auth, secret, &info).unwrap()
        })
        .unwrap();
        let key = derive::<16>(&header[..16], &ikm, b"Content-Encoding: aes128gcm\0").unwrap();
        let nonce = derive::<12>(&header[..16], &ikm, b"Content-Encoding: nonce\0").unwrap();
        let key = aead::LessSafeKey::new(aead::UnboundKey::new(&aead::AES_128_GCM, &key).unwrap());
        let data = key
            .open_in_place(
                aead::Nonce::assume_unique_for_key(nonce),
                aead::Aad::empty(),
                record,
            )
            .unwrap();
        assert_eq!(data, [clear, &[2]].concat());
        assert!(encrypt(&sub, &[0; 3994]).is_none());
    }
    #[test]
    fn vapid_signed_per_origin() {
        let mut signer = Vapid::new(p256::SecretKey::random(
            &mut p256::elliptic_curve::rand_core::OsRng,
        ));
        let auth = signer.header("https://example.org", 10);
        let (token, _) = auth
            .strip_prefix("vapid t=")
            .unwrap()
            .split_once(", k=")
            .unwrap();
        let (body, sig) = token.rsplit_once('.').unwrap();
        let sig = Signature::from_slice(&B64.decode(sig).unwrap()).unwrap();
        signer
            .key
            .verifying_key()
            .verify(body.as_bytes(), &sig)
            .unwrap();
        assert_eq!(auth, signer.header("https://example.org", 100));
        assert_ne!(auth, signer.header("https://example.net", 100));
        assert_ne!(auth, signer.header("https://example.org", 50000));
    }
}
