//! Read-only Bitwarden account-v1 decrypt path (spike). From the public algorithm
//! description; not derived from bitwarden/sdk-internal. ~100 lines, no unsafe.
use aes::cipher::{block_padding::Pkcs7, BlockDecryptMut, KeyIvInit};
use base64::{engine::general_purpose::STANDARD as B64, Engine};
use hmac::{Hmac, Mac};
use sha2::Sha256;
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

type HmacSha256 = Hmac<Sha256>;
#[derive(Debug, PartialEq)]
pub enum Error { Format, Mac, Unsupported(u8), Padding, Kdf }

pub struct Key { pub enc: Zeroizing<[u8; 32]>, pub mac: Zeroizing<[u8; 32]> }

pub fn master_key_pbkdf2(password: &str, email: &str, iters: u32) -> Result<Zeroizing<[u8; 32]>, Error> {
    if iters < 100_000 { return Err(Error::Kdf); }
    let mut k = Zeroizing::new([0u8; 32]);
    pbkdf2::pbkdf2_hmac::<Sha256>(password.as_bytes(), email.trim().to_lowercase().as_bytes(), iters, &mut *k);
    Ok(k)
}
fn hkdf_expand(prk: &[u8], info: &[u8]) -> Zeroizing<[u8; 32]> {
    // single block (32 bytes) of HKDF-Expand-SHA256
    let mut m = HmacSha256::new_from_slice(prk).unwrap();
    m.update(info); m.update(&[1]);
    Zeroizing::new(m.finalize().into_bytes().into())
}
pub fn stretch(mk: &[u8; 32]) -> Key { Key { enc: hkdf_expand(mk, b"enc"), mac: hkdf_expand(mk, b"mac") } }

pub fn decrypt(s: &str, key: &Key) -> Result<Zeroizing<Vec<u8>>, Error> {
    let (t, rest) = s.split_once('.').ok_or(Error::Format)?;
    let t: u8 = t.parse().map_err(|_| Error::Format)?;
    if t != 2 { return Err(Error::Unsupported(t)); } // 0 = no MAC, 7 = COSE (account v2): fail closed
    let p: Vec<Vec<u8>> = rest.split('|').map(|x| B64.decode(x).map_err(|_| Error::Format)).collect::<Result<_, _>>()?;
    if p.len() != 3 || p[0].len() != 16 { return Err(Error::Format); }
    let (iv, ct, tag) = (&p[0], &p[1], &p[2]);
    let mut m = HmacSha256::new_from_slice(&*key.mac).unwrap();
    m.update(iv); m.update(ct);
    if m.finalize().into_bytes().ct_eq(tag).unwrap_u8() != 1 { return Err(Error::Mac); } // before any decrypt
    let pt = cbc::Decryptor::<aes::Aes256>::new_from_slices(&*key.enc, iv).map_err(|_| Error::Format)?
        .decrypt_padded_vec_mut::<Pkcs7>(ct).map_err(|_| Error::Padding)?;
    Ok(Zeroizing::new(pt))
}
pub fn key_from(bytes: &[u8]) -> Result<Key, Error> {
    if bytes.len() != 64 { return Err(Error::Format); }
    Ok(Key { enc: Zeroizing::new(bytes[..32].try_into().unwrap()), mac: Zeroizing::new(bytes[32..].try_into().unwrap()) })
}
pub fn unwrap_user_key(akey: &str, mk: &[u8; 32]) -> Result<Key, Error> { key_from(&decrypt(akey, &stretch(mk))?) }
pub fn item_key(cipher_key: &str, user: &Key) -> Result<Key, Error> { key_from(&decrypt(cipher_key, user)?) }
pub fn dec_string(s: &str, k: &Key) -> Result<String, Error> {
    String::from_utf8(decrypt(s, k)?.to_vec()).map_err(|_| Error::Format)
}

/// Argon2id master key: salt = SHA-256(email), memory in MiB (Bitwarden convention).
pub fn master_key_argon2id(password: &str, email: &str, iters: u32, mem_mib: u32, par: u32) -> Result<Zeroizing<[u8; 32]>, Error> {
    use sha2::Digest;
    let salt = Sha256::digest(email.trim().to_lowercase().as_bytes());
    let params = argon2::Params::new(mem_mib * 1024, iters, par, Some(32)).map_err(|_| Error::Kdf)?;
    let mut k = Zeroizing::new([0u8; 32]);
    argon2::Argon2::new(argon2::Algorithm::Argon2id, argon2::Version::V0x13, params)
        .hash_password_into(password.as_bytes(), &salt, &mut *k).map_err(|_| Error::Kdf)?;
    Ok(k)
}

/// RFC 6238 (SHA-1 only here; otpauth algorithm/digits/period parameters left to the real build).
pub fn totp_sha1(base32_secret: &str, unix: u64, digits: u32) -> Option<String> {
    let mut bits = 0u32; let mut acc = 0u32; let mut key = Vec::new();
    for ch in base32_secret.bytes().filter(|c| *c != b' ' && *c != b'=') {
        let v = match ch.to_ascii_uppercase() { c @ b'A'..=b'Z' => c - b'A', c @ b'2'..=b'7' => c - b'2' + 26, _ => return None };
        acc = (acc << 5) | v as u32; bits += 5;
        if bits >= 8 { bits -= 8; key.push((acc >> bits) as u8); acc &= (1 << bits) - 1; }
    }
    let mut m = Hmac::<sha1::Sha1>::new_from_slice(&key).ok()?;
    m.update(&(unix / 30).to_be_bytes());
    let h = m.finalize().into_bytes(); let o = (h[19] & 15) as usize;
    let n = u32::from_be_bytes([h[o] & 0x7f, h[o + 1], h[o + 2], h[o + 3]]) % 10u32.pow(digits);
    Some(format!("{:0w$}", n, w = digits as usize))
}
