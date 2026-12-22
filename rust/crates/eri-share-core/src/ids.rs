// SPDX-License-Identifier: MPL-2.0
//! Ids and passwords. Randomness comes from the operating system (`/dev/urandom`), never from a clock or a counter.

use std::io::Read;

/// A share id is 16 random bytes in unpadded base64url: 22 characters.
pub const ID_LEN: usize = 22;
const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
/// No `0 O 1 I l` look-alikes: 54 characters.
const PW_ALPHABET: &[u8; 54] = b"23456789abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ";

pub fn random_bytes<const N: usize>() -> std::io::Result<[u8; N]> {
    let mut b = [0_u8; N];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(b)
}

pub fn b64url(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for c in bytes.chunks(3) {
        let n = (u32::from(c[0]) << 16)
            | (u32::from(*c.get(1).unwrap_or(&0)) << 8)
            | u32::from(*c.get(2).unwrap_or(&0));
        let chars = c.len() + 1;
        for i in 0..chars {
            out.push(B64[((n >> (18 - 6 * i)) & 63) as usize] as char);
        }
    }
    out
}

pub fn new_id() -> std::io::Result<String> {
    Ok(b64url(&random_bytes::<16>()?))
}

/// The canonical spelling only: 22 characters of the alphabet whose last one carries just the two significant bits, so one
/// id has one spelling and a path never has an alias.
pub fn valid_id(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() == ID_LEN
        && b.iter().all(|c| B64.contains(c))
        && matches!(b[ID_LEN - 1], b'A' | b'Q' | b'g' | b'w')
}

/// A generated password: 16 characters in four groups, about 92 bits.
pub fn new_password() -> std::io::Result<String> {
    let mut out = String::with_capacity(19);
    let mut n = 0;
    while n < 16 {
        for b in random_bytes::<32>()? {
            // 216 = 4 * 54: no modulo bias
            if b < 216 && n < 16 {
                if n > 0 && n % 4 == 0 {
                    out.push('-');
                }
                out.push(PW_ALPHABET[(b % 54) as usize] as char);
                n += 1;
            }
        }
    }
    Ok(out)
}

/// A short stable label of an id for logs: it names a share to the operator without being the id.
pub fn short(id: &str) -> String {
    blake3::hash(id.as_bytes()).to_hex()[..12].to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_are_canonical_and_unique() {
        let a = new_id().unwrap();
        assert!(valid_id(&a));
        assert_ne!(a, new_id().unwrap());
        assert!(!valid_id("short"));
        assert!(!valid_id(&"A".repeat(23)));
        // a non-canonical last character is an alias of another id: refused
        assert!(!valid_id("AAAAAAAAAAAAAAAAAAAAAB"));
        assert!(valid_id("AAAAAAAAAAAAAAAAAAAAAA"));
        assert!(!valid_id("../../../../etc/passwd/"));
        assert!(!valid_id("AAAAAAAAAAAAAAAAAAAA/A"));
    }

    #[test]
    fn b64url_known_value() {
        assert_eq!(b64url(b"foobar"), "Zm9vYmFy");
        assert_eq!(b64url(&[0xfb, 0xff]), "-_8");
        assert_eq!(b64url(&[0; 16]), "AAAAAAAAAAAAAAAAAAAAAA");
    }

    #[test]
    fn password_shape() {
        let p = new_password().unwrap();
        assert_eq!(p.len(), 19);
        assert_eq!(p.matches('-').count(), 3);
        assert!(p.chars().all(|c| c == '-' || c.is_ascii_alphanumeric()));
        assert!(!p.contains(['0', 'O', '1', 'I', 'l']));
    }
}
