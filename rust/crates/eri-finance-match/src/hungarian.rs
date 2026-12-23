// SPDX-License-Identifier: MPL-2.0
//! Exact maximum-weight bipartite assignment (Hungarian algorithm, O(n^3)) on integer values.
//! Integers on purpose: floating costs make ties platform- and order-dependent.

/// `value[r][c]` is the gain of giving row `r` to column `c`; 0 means "no edge" (the row stays
/// unmatched). Returns, for every row, the matched column or `None`. Deterministic: the same matrix
/// always gives the same answer, and equal-value optima are resolved by the algorithm's fixed scan
/// order (callers sort rows and columns by id and fold a rank penalty into the values).
pub fn max_assignment(value: &[Vec<i64>]) -> Vec<Option<usize>> {
    let rows = value.len();
    let cols = value.first().map_or(0, Vec::len);
    let n = rows.max(cols);
    if n == 0 {
        return Vec::new();
    }
    // Min-cost on the negated values over a square matrix padded with zeros.
    let cost = |r: usize, c: usize| -> i64 {
        if r < rows && c < cols {
            -value[r][c]
        } else {
            0
        }
    };
    const INF: i64 = i64::MAX / 4;
    let mut u = vec![0i64; n + 1];
    let mut v = vec![0i64; n + 1];
    let mut p = vec![0usize; n + 1];
    let mut way = vec![0usize; n + 1];
    for i in 1..=n {
        p[0] = i;
        let mut j0 = 0usize;
        let mut minv = vec![INF; n + 1];
        let mut used = vec![false; n + 1];
        loop {
            used[j0] = true;
            let i0 = p[j0];
            let mut delta = INF;
            let mut j1 = 0usize;
            for j in 1..=n {
                if !used[j] {
                    let cur = cost(i0 - 1, j - 1) - u[i0] - v[j];
                    if cur < minv[j] {
                        minv[j] = cur;
                        way[j] = j0;
                    }
                    if minv[j] < delta {
                        delta = minv[j];
                        j1 = j;
                    }
                }
            }
            for j in 0..=n {
                if used[j] {
                    u[p[j]] += delta;
                    v[j] -= delta;
                } else {
                    minv[j] -= delta;
                }
            }
            j0 = j1;
            if p[j0] == 0 {
                break;
            }
        }
        loop {
            let j1 = way[j0];
            p[j0] = p[j1];
            j0 = j1;
            if j0 == 0 {
                break;
            }
        }
    }
    let mut out = vec![None; rows];
    for j in 1..=n {
        let r = p[j] - 1;
        if r < rows && j - 1 < cols && value[r][j - 1] > 0 {
            out[r] = Some(j - 1);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn total(v: &[Vec<i64>], a: &[Option<usize>]) -> i64 {
        a.iter()
            .enumerate()
            .filter_map(|(r, c)| c.map(|c| v[r][c]))
            .sum()
    }

    #[test]
    fn beats_greedy() {
        // Greedy takes (0,0)=10 then (1,1)=1 = 11; the optimum is 9 + 9 = 18.
        let v = vec![vec![10, 9], vec![9, 1]];
        let a = max_assignment(&v);
        assert_eq!(total(&v, &a), 18);
    }

    #[test]
    fn rectangular_and_no_edges() {
        let v = vec![vec![0, 0, 5], vec![0, 0, 0]];
        let a = max_assignment(&v);
        assert_eq!(a, vec![Some(2), None]);
        assert!(max_assignment(&[]).is_empty());
    }
}
