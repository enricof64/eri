// SPDX-License-Identifier: MPL-2.0
import Foundation

/// The opaque page the system hands back to `enumerateItems(for:startingAt:)`: the offset into the folder's listing, as 8 bytes.
public enum PageToken {
    public static func encode(_ offset: Int) -> Data {
        var v = UInt64(offset).bigEndian
        return Data(bytes: &v, count: 8)
    }
    /// A token that is not ours (or the system's initial page marker) reads as the start.
    public static func decode(_ d: Data?) -> Int {
        guard let d, d.count == 8 else { return 0 }
        let v = d.reduce(UInt64(0)) { ($0 << 8) | UInt64($1) }
        return v > UInt64(Int32.max) ? 0 : Int(v)
    }
}

public struct ListingStep: Equatable, Sendable {
    public let items: [Item]
    public let next: Data?   // nil: that was the last page
}

/// One page of a folder for the enumerator. The page size is a number of items; the system asks again with `next` until it is nil.
public func listingStep(_ backend: Backend, folder: String, page: Data?, pageSize: Int = 200) throws -> ListingStep {
    let offset = PageToken.decode(page)
    let p = try backend.children(folder, offset: offset, limit: pageSize)
    let end = offset + p.items.count
    return ListingStep(items: p.items, next: (end < p.total && !p.items.isEmpty) ? PageToken.encode(end) : nil)
}
