// SPDX-License-Identifier: MPL-2.0
// Thumbnails for the Finder: which items get one, the size the server can make, and a cache keyed by the version of the bytes.
// The server makes 128, 256 and 512 pixel thumbnails of pictures it can decode (`GET /items/{id}/thumb?size=`); anything else shows the
// icon of its kind. Pure types over a `ThumbnailSource`, tested on Linux.
import Foundation

public enum ThumbnailSize {
    public static let allowed = [128, 256, 512]
    /// The smallest size the server makes that is at least as large as asked; larger than 512 asks for 512.
    public static func snap(_ requested: Int) -> Int { allowed.first { $0 >= requested } ?? allowed.last! }
}

/// File types the server decodes into a thumbnail. Decided by the name, so it costs no request.
public let thumbnailExtensions: Set<String> = ["jpg", "jpeg", "png", "webp", "gif", "tif", "tiff", "bmp"]

public func isThumbnailable(_ item: Item) -> Bool {
    guard !item.isDir, item.hash != nil else { return false }
    return thumbnailExtensions.contains((item.name as NSString).pathExtension.lowercased())
}

/// A thumbnail belongs to one version of one file at one size: an edit makes a new key, so no stale picture survives it.
public struct ThumbnailKey: Hashable, Sendable {
    public let id: String
    public let contentVersion: String
    public let size: Int
    public init(id: String, contentVersion: String, size: Int) { self.id = id; self.contentVersion = contentVersion; self.size = size }
}

public struct ThumbnailRoute: Equatable, Sendable {
    public let path: String
    public let query: [String]
    public static func of(_ id: String, size: Int) -> ThumbnailRoute { ThumbnailRoute(path: "/items/\(id)/thumb", query: ["size=\(ThumbnailSize.snap(size))"]) }
}

public protocol ThumbnailSource: AnyObject, Sendable {
    /// The encoded picture. `notFound` when the server has none for this item.
    func thumbnail(_ id: String, size: Int) throws -> Data
}

/// Least recently used, limited by bytes.
public final class ThumbnailCache: @unchecked Sendable {
    private let lock = NSLock()
    private var store: [ThumbnailKey: Data] = [:]
    private var order: [ThumbnailKey] = []      // oldest first
    private var used = 0
    public let byteBudget: Int
    public init(byteBudget: Int = 32 * 1024 * 1024) { self.byteBudget = byteBudget }

    public var bytes: Int { lock.lock(); defer { lock.unlock() }; return used }
    public var count: Int { lock.lock(); defer { lock.unlock() }; return store.count }

    public func get(_ k: ThumbnailKey) -> Data? {
        lock.lock(); defer { lock.unlock() }
        guard let d = store[k] else { return nil }
        order.removeAll { $0 == k }; order.append(k)
        return d
    }
    public func put(_ k: ThumbnailKey, _ d: Data) {
        lock.lock(); defer { lock.unlock() }
        guard d.count <= byteBudget else { return }
        if let old = store[k] { used -= old.count; order.removeAll { $0 == k } }
        store[k] = d; order.append(k); used += d.count
        while used > byteBudget, let oldest = order.first {
            order.removeFirst()
            if let d = store.removeValue(forKey: oldest) { used -= d.count }
        }
    }
}

public final class Thumbnailer: @unchecked Sendable {
    private let source: ThumbnailSource
    private let cache: ThumbnailCache
    private let lock = NSLock()
    private var noPicture: Set<ThumbnailKey> = []     // the server said there is none: do not ask again for this version
    public init(source: ThumbnailSource, cache: ThumbnailCache = ThumbnailCache()) { self.source = source; self.cache = cache }

    /// The picture for `item` at about `requested` pixels, or nil when it has none (not a picture, a folder, no hash, or the server has none).
    /// A network failure is thrown so the system asks again; "none" is remembered for that version of the file.
    public func thumbnail(for item: Item, requested: Int) throws -> Data? {
        guard isThumbnailable(item) else { return nil }
        let key = ThumbnailKey(id: item.id, contentVersion: item.contentVersion, size: ThumbnailSize.snap(requested))
        if let d = cache.get(key) { return d }
        lock.lock(); let known = noPicture.contains(key); lock.unlock()
        if known { return nil }
        do {
            let d = try source.thumbnail(item.id, size: key.size)
            cache.put(key, d)
            return d
        } catch BackendErrorCode.notFound {
            lock.lock(); if noPicture.count >= 2000 { noPicture.removeAll() }; noPicture.insert(key); lock.unlock()
            return nil
        }
    }
}
