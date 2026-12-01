// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

public enum DiffOp: Equatable, Sendable {
    case same(String)
    case removed(String)
    case added(String)
}

/// Word-level difference between the original and the result. Tokens are runs of letters/digits, or one
/// other character (space, punctuation, newline), so the preview highlights words and keeps the layout.
public func wordDiff(_ a: String, _ b: String) -> [DiffOp] {
    let ta = tokens(a), tb = tokens(b)
    let d = tb.difference(from: ta)
    var removed = Set<Int>(), inserted = Set<Int>()
    for c in d {
        switch c {
        case .remove(let off, _, _): removed.insert(off)
        case .insert(let off, _, _): inserted.insert(off)
        }
    }
    var ops: [DiffOp] = []
    func push(_ op: DiffOp) {
        switch (ops.last, op) {
        case (.same(let x)?, .same(let y)): ops[ops.count - 1] = .same(x + y)
        case (.removed(let x)?, .removed(let y)): ops[ops.count - 1] = .removed(x + y)
        case (.added(let x)?, .added(let y)): ops[ops.count - 1] = .added(x + y)
        default: ops.append(op)
        }
    }
    var i = 0, j = 0
    while i < ta.count || j < tb.count {
        if i < ta.count, removed.contains(i) { push(.removed(ta[i])); i += 1 }
        else if j < tb.count, inserted.contains(j) { push(.added(tb[j])); j += 1 }
        else if i < ta.count { push(.same(ta[i])); i += 1; j += 1 }
        else { push(.added(tb[j])); j += 1 }
    }
    return ops
}

func tokens(_ s: String) -> [String] {
    var out: [String] = [], cur = ""
    for ch in s {
        if ch.isLetter || ch.isNumber {
            cur.append(ch)
        } else {
            if !cur.isEmpty { out.append(cur); cur = "" }
            out.append(String(ch))
        }
    }
    if !cur.isEmpty { out.append(cur) }
    return out
}
