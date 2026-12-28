// SPDX-License-Identifier: MPL-2.0
import Foundation

/// What a content write ended as. A conflict never overwrites: the server keeps its version under the name and the local bytes live on as a
/// new file next to it (the same rule as the folder engine, docs/dev/eri-files-sync.md "Conflicts").
public enum ModifyOutcome: Equatable, Sendable {
    case done(Item)
    case conflicted(server: Item, copy: Item)
}

/// Write new content on top of the version the system saw (`baseEtag`). A stale base (the item changed on the server meanwhile) turns the
/// local bytes into `name (conflict <device> <date>).ext` in the same folder and answers with the server's current item, whose content the
/// system must fetch again.
public func replaceOrConflictCopy(_ b: WritableBackend, id: String, baseEtag: String, file: URL, device: String, now: Date = Date()) throws -> ModifyOutcome {
    do {
        return .done(try b.replaceContent(id, from: file, baseEtag: baseEtag))
    } catch BackendErrorCode.stale {
        let server = try b.item(id)
        let copy = try b.createFile(parent: server.parent ?? Item.rootId, name: conflictName(server.name, device: device, date: now), from: file)
        return .conflicted(server: server, copy: copy)
    }
}

/// Create a file. A taken name is NEVER overwritten and the server's file is never renamed: when `mayAlreadyExist` (a retry after an answer that
/// never arrived) and the file there has the same BLAKE3 as ours, that is our own earlier upload and it is adopted (same size is not enough: two
/// different files can have the same size). Any other file holding the name keeps it, and the new bytes go up as
/// `name (conflict <device> <date>).ext` next to it: the repo's conflict rule (the server keeps the name, the local bytes survive as a copy).
public func createFileTolerant(_ b: WritableBackend, parent: String, name: String, file: URL, mayAlreadyExist: Bool, device: String, now: Date = Date()) throws -> Item {
    do {
        return try b.createFile(parent: parent, name: name, from: file)
    } catch BackendErrorCode.nameExists {
        if mayAlreadyExist, let ours = try? Blake3.hex(ofFile: file) {
            var offset = 0
            scan: while true {
                let page = try b.children(parent, offset: offset, limit: 200)
                if let same = page.items.first(where: { $0.name == name && !$0.isDir }), same.hash == ours { return same }
                offset += page.items.count
                if page.items.isEmpty || offset >= page.total { break scan }
            }
        }
        return try b.createFile(parent: parent, name: conflictName(name, device: device, date: now), from: file)
    }
}
