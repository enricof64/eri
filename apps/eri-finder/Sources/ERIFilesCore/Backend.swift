// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The stable error codes of the C ABI (`rust/crates/eri-files-sync-ffi/include/eri_files_sync.h`).
public enum BackendErrorCode: String, Error, Sendable {
    case badArgument = "bad_argument", badConfig = "bad_config", badHandle = "bad_handle", notFound = "not_found",
         notAFile = "not_a_file", forbidden, changed, offline, transport, io, `internal`
}

/// What the extension needs of the data side. The real one wraps the C ABI (`eri_fs_*`); tests pass `FakeBackend`.
/// Every call blocks, as the C ABI does; the Apple layer calls it off the main thread.
public protocol Backend: AnyObject, Sendable {
    func item(_ id: String) throws -> Item
    func children(_ id: String, offset: Int, limit: Int) throws -> ChildrenPage
    func currentAnchor() throws -> Int64
    func changesSince(_ anchor: Int64) throws -> ChangeSet
    func fetch(_ id: String, to destination: URL) throws -> FetchResult
}

public struct ChildrenPage: Equatable, Sendable {
    public let items: [Item]
    public let total: Int
    public init(items: [Item], total: Int) { self.items = items; self.total = total }
}

public enum ChangeKind: String, Sendable { case upsert, delete }
public struct Change: Equatable, Sendable {
    public let id: String
    public let kind: ChangeKind
    public init(id: String, kind: ChangeKind) { self.id = id; self.kind = kind }
}

/// `expired` is `eri_fs_changes_since` answering "I cannot say": the system enumerates again.
public enum ChangeSet: Equatable, Sendable {
    case expired
    case changes([Change], anchor: Int64)
}

public struct FetchResult: Equatable, Sendable {
    public let hash: String
    public let size: Int64
    public init(hash: String, size: Int64) { self.hash = hash; self.size = size }
}
