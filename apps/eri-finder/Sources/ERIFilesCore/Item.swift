// SPDX-License-Identifier: MPL-2.0
import Foundation

/// One entry of a space, as the Rust core (`eri_fs_item` / `eri_fs_children`) reports it. Invented data in every test.
public struct Item: Equatable, Hashable, Sendable {
    public let id: String            // the server item id (a UUID), or `Item.rootId` for the space root
    public let parent: String?       // nil only for the root
    public let name: String
    public let isDir: Bool
    public let size: Int64
    public let hash: String?         // hex BLAKE3 of the content, nil for folders
    public let contentVersion: String   // the server etag of a file (revision + hash prefix); one constant for a folder
    public let metadataVersion: String  // the place revision (name and folder)
    public let dirRev: Int64?           // folders only: what a recursive delete is conditional on
    public let modified: Date?

    public static let rootId = "root"

    /// The same item, but at the version of the bytes that were really fetched (the server may have moved on while they travelled).
    public func atContentVersion(_ v: String) -> Item {
        Item(id: id, parent: parent, name: name, isDir: isDir, size: size, hash: hash, contentVersion: v, metadataVersion: metadataVersion, dirRev: dirRev, modified: modified)
    }

    public init(id: String, parent: String?, name: String, isDir: Bool, size: Int64 = 0, hash: String? = nil,
                contentVersion: String = "1", metadataVersion: String = "1", dirRev: Int64? = nil, modified: Date? = nil) {
        self.id = id; self.parent = parent; self.name = name; self.isDir = isDir; self.size = size
        self.hash = hash; self.contentVersion = contentVersion; self.metadataVersion = metadataVersion
        self.dirRev = dirRev; self.modified = modified
    }
}

/// What the person may do with an item. Read-only until Slice 2; a viewer stays read-only after it.
public struct Capabilities: OptionSet, Equatable, Sendable {
    public let rawValue: Int
    public init(rawValue: Int) { self.rawValue = rawValue }
    public static let reading = Capabilities(rawValue: 1)
    public static let writing = Capabilities(rawValue: 2)
    public static let deleting = Capabilities(rawValue: 4)
    public static let renaming = Capabilities(rawValue: 8)
    public static let addingChildren = Capabilities(rawValue: 16)
    public static let readOnly: Capabilities = [.reading]
    public static let editor: Capabilities = [.reading, .writing, .deleting, .renaming, .addingChildren]
}

/// The role of the member in a space (the server's words). Slice 1 never grants more than `.readOnly`, whatever the role.
public enum Role: String, Sendable { case owner, editor, viewer }

public enum Slice: Int, Sendable { case one = 1, two = 2 }

public func capabilities(role: Role, slice: Slice) -> Capabilities {
    if slice == .one { return .readOnly }
    return role == .viewer ? .readOnly : .editor
}
