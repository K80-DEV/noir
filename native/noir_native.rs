//! The part of NOIR's server that is worth writing in Rust: comparing a question with every stored message when it
//! searches by meaning. It is optional. Without it NOIR does the same in Python. How to build it: README.md.
//!
//! No crates, no state, no threads, nothing is allocated, and no file or network is touched.

/// NOIR only uses a library that answers with the number it knows.
#[no_mangle]
pub extern "C" fn noir_native_version() -> u32 {
    1
}

/// The dot product of two rows of `n` numbers.
///
/// # Safety
/// `a` and `b` point to `n` numbers each. NOIR checks the length of a stored row before it calls this.
#[no_mangle]
pub unsafe extern "C" fn noir_dot(a: *const f32, b: *const u8, n: usize) -> f64 {
    let a = std::slice::from_raw_parts(a, n);
    let b = std::slice::from_raw_parts(b, n * 4); // bytes, because SQLite promises no alignment
    dot(a, b)
}

fn dot(a: &[f32], b: &[u8]) -> f64 {
    const LANES: usize = 16; // so many sums side by side let the compiler use the wide registers
    let number = |x: &[u8]| f32::from_le_bytes([x[0], x[1], x[2], x[3]]);
    let mut sums = [0f32; LANES];
    let (rows_a, rows_b) = (a.chunks_exact(LANES), b.chunks_exact(LANES * 4));
    let rest: f64 = rows_a
        .remainder()
        .iter()
        .zip(rows_b.remainder().chunks_exact(4))
        .map(|(x, y)| (*x * number(y)) as f64)
        .sum();
    for (x, y) in rows_a.zip(rows_b) {
        for i in 0..LANES {
            sums[i] += x[i] * number(&y[i * 4..i * 4 + 4]);
        }
    }
    sums.iter().map(|x| *x as f64).sum::<f64>() + rest
}

#[cfg(test)]
mod tests {
    #[test]
    fn every_length() {
        for n in 0..100usize {
            let a: Vec<f32> = (0..n).map(|i| i as f32 - 7.0).collect();
            let b: Vec<u8> = (0..n).flat_map(|i| (i as f32 * 0.5).to_le_bytes()).collect();
            let want: f64 = (0..n).map(|i| (i as f64 - 7.0) * i as f64 * 0.5).sum();
            assert_eq!(super::dot(&a, &b), want, "{n}");
        }
    }
}
