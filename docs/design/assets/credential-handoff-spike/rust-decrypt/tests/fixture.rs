use bwdecrypt::*;
use serde_json::Value;
#[test]
fn decrypts_items_written_by_the_official_cli() {
    let f: Value = serde_json::from_str(&std::fs::read_to_string("../fixture.json").expect("run make_fixture.py first (fixture.json is generated, not committed)")).unwrap();
    let mk = master_key_pbkdf2(f["password"].as_str().unwrap(), f["email"].as_str().unwrap(), f["iterations"].as_u64().unwrap() as u32).unwrap();
    let user = unwrap_user_key(f["user_key_enc"].as_str().unwrap(), &mk).unwrap();
    let items = f["items"].as_array().unwrap();
    assert!(items.len() >= 3);
    for it in items {
        let c = &it["cipher"];
        let k = item_key(c["key"].as_str().unwrap(), &user).unwrap();
        for (field, ct) in [("name", &c["name"]), ("username", &c["login"]["username"]), ("password", &c["login"]["password"])] {
            assert_eq!(dec_string(ct.as_str().unwrap(), &k).unwrap(), it["expect"][field].as_str().unwrap(), "{field}");
        }
    }
}
#[test]
fn rejects_tamper_wrong_password_and_unsupported_types() {
    let f: Value = serde_json::from_str(&std::fs::read_to_string("../fixture.json").expect("run make_fixture.py first (fixture.json is generated, not committed)")).unwrap();
    let ak = f["user_key_enc"].as_str().unwrap();
    let bad = master_key_pbkdf2("wrong password", f["email"].as_str().unwrap(), 600000).unwrap();
    assert!(matches!(unwrap_user_key(ak, &bad), Err(Error::Mac)));
    let mk = master_key_pbkdf2(f["password"].as_str().unwrap(), f["email"].as_str().unwrap(), 600000).unwrap();
    let mut t = ak.to_string(); let n = t.len() - 6; t.replace_range(n..n + 1, if &t[n..n + 1] == "A" { "B" } else { "A" });
    assert!(unwrap_user_key(&t, &mk).is_err());
    let k = stretch(&mk);
    assert_eq!(decrypt("0.AAAAAAAAAAAAAAAAAAAAAA==|AAAA", &k).err(), Some(Error::Unsupported(0)));
    assert_eq!(decrypt("7.pQEEAlAAAAAAAAAAAAAAAAAAAAADOAA=", &k).err(), Some(Error::Unsupported(7)));
    assert_eq!(master_key_pbkdf2("x", "a@b.c", 1000).err(), Some(Error::Kdf));
}

#[test]
fn argon2id_account_unwraps_to_the_same_key_the_cli_accepted() {
    use sha2::{Digest, Sha256};
    let f: Value = serde_json::from_str(&std::fs::read_to_string("../fixture.json").expect("run make_fixture.py first (fixture.json is generated, not committed)")).unwrap();
    let a = &f["argon"];
    let mk = master_key_argon2id(a["password"].as_str().unwrap(), a["email"].as_str().unwrap(),
        a["iterations"].as_u64().unwrap() as u32, a["memory_mib"].as_u64().unwrap() as u32, a["parallelism"].as_u64().unwrap() as u32).unwrap();
    let k = unwrap_user_key(a["user_key_enc"].as_str().unwrap(), &mk).unwrap();
    let mut both = k.enc.to_vec(); both.extend_from_slice(&*k.mac);
    assert_eq!(sha2_hex(&Sha256::digest(&both)), a["user_key_sha256"].as_str().unwrap());
}
fn sha2_hex(b: &[u8]) -> String { b.iter().map(|x| format!("{:02x}", x)).collect() }

#[test]
fn totp_and_uris_from_the_fixture() {
    // RFC 6238 appendix B, SHA-1, "12345678901234567890" = GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
    assert_eq!(totp_sha1("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59, 8).unwrap(), "94287082");
    let f: Value = serde_json::from_str(&std::fs::read_to_string("../fixture.json").expect("run make_fixture.py first (fixture.json is generated, not committed)")).unwrap();
    let mk = master_key_pbkdf2(f["password"].as_str().unwrap(), f["email"].as_str().unwrap(), 600000).unwrap();
    let user = unwrap_user_key(f["user_key_enc"].as_str().unwrap(), &mk).unwrap();
    let mut n = 0;
    for it in f["items"].as_array().unwrap() {
        let c = &it["cipher"]; let k = item_key(c["key"].as_str().unwrap(), &user).unwrap();
        if let Some(t) = c["login"]["totp"].as_str() {
            let seed = dec_string(t, &k).unwrap(); assert_eq!(seed, it["expect"]["totp"].as_str().unwrap()); n += 1;
            assert!(seed.contains("secret=JBSWY3DPEHPK3PXP"));
        }
        for (i, u) in c["login"]["uris"].as_array().unwrap().iter().enumerate() {
            assert_eq!(dec_string(u["uri"].as_str().unwrap(), &k).unwrap(), it["expect"]["uris"][i].as_str().unwrap());
        }
    }
    assert_eq!(n, 1);
}
