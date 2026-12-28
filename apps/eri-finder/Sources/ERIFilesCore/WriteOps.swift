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
///
/// A stale answer whose server content IS our bytes (same BLAKE3) is our own earlier write whose reply never arrived (the system retries the
/// same change): that is `done`, never a conflict copy of the person's own file.
public func replaceOrConflictCopy(_ b: WritableBackend, id: String, baseEtag: String, file: URL, device: String, now: Date = Date()) throws -> ModifyOutcome {
    do {
        return .done(try b.replaceContent(id, from: file, baseEtag: baseEtag))
    } catch BackendErrorCode.stale {
        let server = try b.item(id)
        if let theirs = server.hash, !theirs.isEmpty, let ours = try? Blake3.hex(ofFile: file), ours == theirs.lowercased() { return .done(server) }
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
                if let same = page.items.first(where: { nameKey($0.name) == nameKey(name) && !$0.isDir }), same.hash == ours { return same }
                offset += page.items.count
                if page.items.isEmpty || offset >= page.total { break scan }
            }
        }
        return try b.createFile(parent: parent, name: conflictName(name, device: device, date: now), from: file)
    }
}

/// The server compares names by a key that ignores case and Unicode normalisation (`name_key`), exactly like APFS: `Notes.txt` and
/// `notes.txt` (or an NFC and an NFD `Café`) are the SAME name for it. Searching a folder for "the item that holds this name" must use it.
public func nameKey(_ name: String) -> String { name.precomposedStringWithCanonicalMapping.lowercased() }

/// Create a folder. A folder already holding the name is adopted (a retry, or the same folder made on both sides). A FILE holding the name
/// keeps it and the new folder goes up as `name (conflict <device> <date>)`: answering the system's collision error instead would make the
/// system rename the server's item (seen with files, section 12.4 of docs/dev/eri-files-finder.md).
public func createFolderTolerant(_ b: WritableBackend, parent: String, name: String, device: String, now: Date = Date()) throws -> Item {
    do {
        return try b.createFolder(parent: parent, name: name)
    } catch BackendErrorCode.nameExists {
        var offset = 0
        while true {
            let page = try b.children(parent, offset: offset, limit: 200)
            if let same = page.items.first(where: { nameKey($0.name) == nameKey(name) }) {
                if same.isDir { return same }
                break
            }
            offset += page.items.count
            if page.items.isEmpty || offset >= page.total { break }
        }
        return try b.createFolder(parent: parent, name: conflictName(name, device: device, date: now, keepExtension: false))
    }
}

/// Rename or move. When the target name is taken on the server (made there while this Mac did not know it yet), the server's item keeps the
/// name and ours lands next to it as `name (conflict <device> <date>).ext`: the same rule as a create, never the system's collision error.
public func moveTolerant(_ b: WritableBackend, id: String, toParent: String, name: String, isDir: Bool, device: String, now: Date = Date()) throws -> Item {
    do {
        return try b.move(id, toParent: toParent, name: name)
    } catch BackendErrorCode.nameExists {
        return try b.move(id, toParent: toParent, name: conflictName(name, device: device, date: now, keepExtension: !isDir))
    }
}
