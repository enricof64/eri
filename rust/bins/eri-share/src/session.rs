// SPDX-License-Identifier: MPL-2.0
//! The one cookie, set after a correct password: a random nonce, an expiry and the password epoch, under a keyed BLAKE3 MAC bound to
//! the share id. The key lives in memory only (a restart ends every session, which is acceptable for a two-hour cookie).

use eri_share_core::ids::random_bytes;

pub struct Sessions {
    key: [u8; 32],
}

pub struct Session {
    pub nonce: String,
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

impl Sessions {
    pub fn new() -> std::io::Result<Sessions> {
        Ok(Sessions {
            key: random_bytes::<32>()?,
        })
    }

    fn mac(&self, id: &str, nonce: &str, exp: i64, epoch: u32) -> blake3::Hash {
        blake3::keyed_hash(
            &self.key,
            format!("eri-share-session-v1|{id}|{nonce}|{exp}|{epoch}").as_bytes(),
        )
    }

    /// The cookie value.
    pub fn issue(&self, id: &str, epoch: u32, now: i64, ttl: i64) -> std::io::Result<String> {
        let nonce = hex(&random_bytes::<16>()?);
        let exp = now + ttl;
        Ok(format!(
            "{nonce}.{exp}.{epoch}.{}",
            self.mac(id, &nonce, exp, epoch).to_hex()
        ))
    }

    pub fn check(&self, id: &str, epoch: u32, now: i64, value: &str) -> Option<Session> {
        let mut p = value.split('.');
        let (nonce, exp, ep, mac) = (p.next()?, p.next()?, p.next()?, p.next()?);
        if p.next().is_some() || nonce.len() != 32 || !nonce.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return None;
        }
        let (exp, ep): (i64, u32) = (exp.parse().ok()?, ep.parse().ok()?);
        if ep != epoch || exp <= now {
            return None;
        }
        let got = blake3::Hash::from_hex(mac).ok()?;
        // `Hash` compares in constant time
        (got == self.mac(id, nonce, exp, ep)).then(|| Session {
            nonce: nonce.to_owned(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const ID: &str = "AAAAAAAAAAAAAAAAAAAAAA";

    #[test]
    fn issue_check_and_tamper() {
        let s = Sessions::new().unwrap();
        let v = s.issue(ID, 1, 1000, 60).unwrap();
        assert!(s.check(ID, 1, 1010, &v).is_some());
        assert!(s.check(ID, 1, 1061, &v).is_none(), "expired");
        assert!(s.check(ID, 2, 1010, &v).is_none(), "the password changed");
        assert!(
            s.check("AAAAAAAAAAAAAAAAAAAAQQ", 1, 1010, &v).is_none(),
            "another share"
        );
        let mut t = v.clone();
        t.replace_range(0..1, if v.starts_with('a') { "b" } else { "a" });
        assert!(s.check(ID, 1, 1010, &t).is_none());
        assert!(
            Sessions::new().unwrap().check(ID, 1, 1010, &v).is_none(),
            "another key"
        );
        for junk in ["", "a.b.c.d", "...", &"x".repeat(500)] {
            assert!(s.check(ID, 1, 1010, junk).is_none());
        }
    }
}
