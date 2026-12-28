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

/// Create a file. When the system says it may exist already (a retry after an answer that never arrived) and the same name holds a file of the
/// same size, that is our own earlier upload: adopt it. A different file under that name is kept, and the new bytes become a conflict copy.
public func createFileTolerant(_ b: WritableBackend, parent: String, name: String, file: URL, mayAlreadyExist: Bool, device: String, now: Date = Date()) throws -> Item {
    do {
        return try b.createFile(parent: parent, name: name, from: file)
    } catch BackendErrorCode.nameExists where mayAlreadyExist {
        let size = ((try? FileManager.default.attributesOfItem(atPath: file.path)[.size]) as? NSNumber)?.int64Value ?? -1
        var offset = 0
        while true {
            let page = try b.children(parent, offset: offset, limit: 200)
            if let same = page.items.first(where: { $0.name == name && !$0.isDir }) {
                if same.size == size { return same }
                return try b.createFile(parent: parent, name: conflictName(name, device: device, date: now), from: file)
            }
            offset += page.items.count
            if page.items.isEmpty || offset >= page.total { throw BackendErrorCode.nameExists }
        }
    }
}
