// SPDX-License-Identifier: MPL-2.0
//! Our own generators, on purpose: "same seed, same answer" must not depend on
//! a third-party crate whose algorithms may change in a weekly dependency bump.
//!
//! - `splitmix64` mixes seeds.
//! - `Xoshiro256pp` is xoshiro256++ (public domain, Blackman and Vigna).
//! - normals come from the Box-Muller transform.
//!
//! Every random sequence is a stream derived from `(seed, path index, stream
//! id)`, where the stream id is the hash of an asset name: the result does not
//! depend on how many threads ran or in which order, and two scenarios that
//! name an asset the same way draw the same shocks for it. The only
//! platform dependence is the libm `ln`, `sqrt`, `sin`, `cos` and `exp`.

pub fn splitmix64(state: &mut u64) -> u64 {
    *state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

#[derive(Debug, Clone)]
pub struct Xoshiro256pp {
    s: [u64; 4],
    spare: Option<f64>,
}

impl Xoshiro256pp {
    pub fn from_seed(seed: u64) -> Self {
        let mut sm = seed;
        let s = [
            splitmix64(&mut sm),
            splitmix64(&mut sm),
            splitmix64(&mut sm),
            splitmix64(&mut sm),
        ];
        Self { s, spare: None }
    }

    /// The independent stream of one `(path, stream)` pair; `stream` is a
    /// stable id such as the hash of an asset name.
    pub fn for_stream(seed: u64, path: u64, stream: u64) -> Self {
        let mut sm = seed ^ 0xA076_1D64_78BD_642F;
        let a = splitmix64(&mut sm);
        let mut sm2 = a ^ path.wrapping_mul(0xE703_7ED1_A0B4_28DB);
        let b = splitmix64(&mut sm2);
        let mut sm3 = b ^ stream.wrapping_mul(0x8EBC_6AF0_9C88_C6E3);
        Self::from_seed(splitmix64(&mut sm3))
    }

    pub fn next_u64(&mut self) -> u64 {
        let s = &mut self.s;
        let result = s[0].wrapping_add(s[3]).rotate_left(23).wrapping_add(s[0]);
        let t = s[1] << 17;
        s[2] ^= s[0];
        s[3] ^= s[1];
        s[1] ^= s[2];
        s[0] ^= s[3];
        s[2] ^= t;
        s[3] = s[3].rotate_left(45);
        result
    }

    /// Uniform in the open interval (0, 1).
    pub fn open01(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64 + 0.5) * (1.0 / 9_007_199_254_740_992.0)
    }

    /// Standard normal (Box-Muller, the second value of a pair is kept).
    pub fn normal(&mut self) -> f64 {
        if let Some(z) = self.spare.take() {
            return z;
        }
        let u1 = self.open01();
        let u2 = self.open01();
        let r = (-2.0 * u1.ln()).sqrt();
        let a = std::f64::consts::TAU * u2;
        self.spare = Some(r * a.sin());
        r * a.cos()
    }
}

/// FNV-1a 64 of a name: the stable id of its random stream.
pub fn stream_id(name: &str) -> u64 {
    let mut h: u64 = 0xCBF2_9CE4_8422_2325;
    for b in name.bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x0000_0100_0000_01B3);
    }
    h
}

/// Stream used for bootstrap row choices (it cannot collide with a name in practice).
pub const BOOTSTRAP_STREAM: u64 = 0x0062_6F6F_7473_7472;
