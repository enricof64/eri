// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The stable error codes of the C ABI (`rust/crates/eri-files-sync-ffi/include/eri_files_sync.h`).
public enum BackendErrorCode: String, Error, Sendable {
    case badArgument = "bad_argument", badConfig = "bad_config", badHandle = "bad_handle", notFound = "not_found",
         notAFile = "not_a_file",
         forbidden,      // 403: this one operation is not allowed (a viewer writing): fails that item only
         unauthorized,   // 401, or the space is gone for this device: the token is revoked. The domain is disconnected, nothing is deleted
         integrity,      // a download whose bytes do not hash to what the server says: never installed
         changed, offline, transport, io, `internal`,
         stale,        // a conditional write found the item changed on the server (HTTP 412)
         nameExists,   // the name is taken in that folder (409 name_exists)
         invalidName, noSpace
}

/// What the extension needs of the data side. The real one wraps the C ABI (`eri_fs_*`); tests pass `FakeBackend`.
/// Every call blocks, as the C ABI does; the Apple layer calls it off the main thread.
public protocol Backend: AnyObject, Sendable {
    func item(_ id: String) throws -> Item
    /// Many items at once (`POST /lookup` on the server); the default asks one by one.
    func items(_ ids: [String]) throws -> [String: Item]
    func children(_ id: String, offset: Int, limit: Int) throws -> ChildrenPage
    func currentAnchor() throws -> Int64
    func changesSince(_ anchor: Int64) throws -> ChangeSet
    func fetch(_ id: String, to destination: URL) throws -> FetchResult
    /// The same with a `Progress` the system shows in Finder and cancels; a backend without byte counts ignores it.
    func fetch(_ id: String, to destination: URL, progress: Progress?) throws -> FetchResult
}

public extension Backend {
    func fetch(_ id: String, to destination: URL, progress: Progress?) throws -> FetchResult { try fetch(id, to: destination) }
    /// The current state of many items (a backend with a batch call overrides this). An id that is gone is absent from the answer.
    func items(_ ids: [String]) throws -> [String: Item] { try itemsOneByOne(ids) }
    func itemsOneByOne(_ ids: [String]) throws -> [String: Item] {
        var out: [String: Item] = [:]
        for id in ids {
            do { out[id] = try item(id) } catch BackendErrorCode.notFound { continue }
        }
        return out
    }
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
    case changes([Change], anchor: Int64, more: Bool = false)
}

public struct FetchResult: Equatable, Sendable {
    public let hash: String
    public let size: Int64
    public let etag: String      // the version of the bytes that arrived (the server's etag), "" when unknown
    public let item: Item?       // the item as the server described it right after the download (saves the caller a request), nil when unknown
    public init(hash: String, size: Int64, etag: String = "", item: Item? = nil) { self.hash = hash; self.size = size; self.etag = etag; self.item = item }
}

/// The write half (Slice 2). Every call blocks like the read half. A write is conditional where the server can say "this is what I saw":
/// a stale base is `BackendErrorCode.stale`, never an overwrite.
public protocol WritableBackend: Backend {
    func createFolder(parent: String, name: String) throws -> Item
    /// A new file. `nameExists` when the name is taken (never replaces).
    func createFile(parent: String, name: String, from file: URL) throws -> Item
    /// New content for an existing file, only if the server still holds `baseEtag` (else `stale`).
    func replaceContent(_ id: String, from file: URL, baseEtag: String) throws -> Item
    func move(_ id: String, toParent: String, name: String) throws -> Item
    /// A file goes only if the server still holds `baseEtag` (edit beats delete: else `stale`); a folder goes with the revision just read.
    func delete(_ id: String, baseEtag: String?) throws
}
