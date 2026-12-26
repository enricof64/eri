// SPDX-License-Identifier: MPL-2.0
//! MD5, only to compare with what the document manager says about a file (`original_checksum`) and to reproduce the content hash its
//! ingest keys on. Not a security primitive (the destination checks BLAKE3). Small on purpose: no new dependency.

const S: [u32; 64] = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9,
    14, 20, 5, 9, 14, 20, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 6, 10, 15,
    21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
];

fn k(i: usize) -> u32 {
    // floor(2^32 * abs(sin(i + 1)))
    ((i as f64 + 1.0).sin().abs() * 4_294_967_296.0) as u32
}

pub struct Md5 {
    a: [u32; 4],
    buf: Vec<u8>,
    len: u64,
}

impl Default for Md5 {
    fn default() -> Self {
        Md5 {
            a: [0x6745_2301, 0xefcd_ab89, 0x98ba_dcfe, 0x1032_5476],
            buf: Vec::with_capacity(64),
            len: 0,
        }
    }
}

impl Md5 {
    pub fn new() -> Md5 {
        Md5::default()
    }

    #[allow(clippy::needless_range_loop, clippy::chunks_exact_to_as_chunks)]
    fn block(a: &mut [u32; 4], b: &[u8]) {
        let m: Vec<u32> = b
            .chunks_exact(4)
            .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
            .collect();
        let [mut x, mut y, mut z, mut w] = *a;
        for i in 0..64 {
            let (f, g) = match i / 16 {
                0 => ((y & z) | (!y & w), i),
                1 => ((w & y) | (!w & z), (5 * i + 1) % 16),
                2 => (y ^ z ^ w, (3 * i + 5) % 16),
                _ => (z ^ (y | !w), (7 * i) % 16),
            };
            let t = x
                .wrapping_add(f)
                .wrapping_add(k(i))
                .wrapping_add(m[g])
                .rotate_left(S[i]);
            (x, w, z) = (w, z, y);
            y = y.wrapping_add(t);
        }
        a[0] = a[0].wrapping_add(x);
        a[1] = a[1].wrapping_add(y);
        a[2] = a[2].wrapping_add(z);
        a[3] = a[3].wrapping_add(w);
    }

    pub fn update(&mut self, mut d: &[u8]) {
        self.len += d.len() as u64;
        if !self.buf.is_empty() {
            let take = (64 - self.buf.len()).min(d.len());
            self.buf.extend_from_slice(&d[..take]);
            d = &d[take..];
            if self.buf.len() == 64 {
                let b = std::mem::take(&mut self.buf);
                Md5::block(&mut self.a, &b);
            }
        }
        while d.len() >= 64 {
            Md5::block(&mut self.a, &d[..64]);
            d = &d[64..];
        }
        self.buf.extend_from_slice(d);
    }

    pub fn hex(mut self) -> String {
        let bits = self.len.wrapping_mul(8);
        let mut pad = vec![0x80u8];
        while (self.buf.len() + pad.len()) % 64 != 56 {
            pad.push(0);
        }
        pad.extend_from_slice(&bits.to_le_bytes());
        let len = self.len;
        self.update(&pad);
        self.len = len;
        self.a
            .iter()
            .flat_map(|w| w.to_le_bytes())
            .map(|b| format!("{b:02x}"))
            .collect()
    }
}

pub fn hex_of(d: &[u8]) -> String {
    let mut m = Md5::new();
    m.update(d);
    m.hex()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_vectors() {
        assert_eq!(hex_of(b""), "d41d8cd98f00b204e9800998ecf8427e");
        assert_eq!(hex_of(b"abc"), "900150983cd24fb0d6963f7d28e17f72");
        assert_eq!(
            hex_of(
                b"12345678901234567890123456789012345678901234567890123456789012345678901234567890"
            ),
            "57edf4a22be3c955ac49da2e2107b67a"
        );
    }

    #[test]
    fn chunked_equals_whole() {
        let data: Vec<u8> = (0..1000u32).map(|i| (i * 7) as u8).collect();
        let mut m = Md5::new();
        for c in data.chunks(37) {
            m.update(c);
        }
        assert_eq!(m.hex(), hex_of(&data));
    }
}
