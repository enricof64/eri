// SPDX-License-Identifier: MPL-2.0
import Foundation

public struct SpaceInfo: Equatable, Sendable {
    public let id: String        // `personal-nova`
    public let name: String      // what the person sees
    public let owner: String     // the owner's display name (for a clash)
    public init(id: String, name: String, owner: String) { self.id = id; self.name = name; self.owner = owner }
}

public struct DomainPlan: Equatable, Sendable {
    public let identifier: String    // the space id
    public let displayName: String   // unique among the domains, never contains "/" or ":"
}

/// One File Provider domain per space. Display names must be unique (a clash is `NSFileWriteFileExistsError`): a second space with the same
/// name gets its owner in brackets, and a third one still a number. The order of [spaces] decides who keeps the plain name.
public func planDomains(_ spaces: [SpaceInfo]) -> [DomainPlan] {
    var used = Set<String>()
    return spaces.map { s in
        let base = cleanName(s.name)
        var candidate = base
        if used.contains(candidate.lowercased()) { candidate = "\(base) (\(cleanName(s.owner)))" }
        var n = 2
        while used.contains(candidate.lowercased()) { candidate = "\(base) (\(cleanName(s.owner)) \(n))"; n += 1 }
        used.insert(candidate.lowercased())
        return DomainPlan(identifier: s.id, displayName: candidate)
    }
}

func cleanName(_ s: String) -> String {
    let t = s.map { $0 == "/" || $0 == ":" ? "-" : $0 }.filter { !($0.unicodeScalars.first.map { $0.value < 32 } ?? false) }
    let r = String(t).trimmingCharacters(in: .whitespaces)
    return r.isEmpty ? "ERI Files" : String(r.prefix(60))
}

/// The name of a Desktop shortcut (a Finder alias) to a space or a folder: a file name that never overwrites another one.
public func shortcutName(_ target: String, existing: Set<String>) -> String {
    let base = cleanName(target)
    if !existing.contains(base) { return base }
    var n = 2
    while existing.contains("\(base) \(n)") { n += 1 }
    return "\(base) \(n)"
}
