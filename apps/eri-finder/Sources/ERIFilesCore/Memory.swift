// SPDX-License-Identifier: MPL-2.0
import Foundation

/// Runs `body` inside an autorelease pool where the platform has one (Apple), and plainly elsewhere (Linux has no such thing).
///
/// Why it exists: `FileHandle.read(upToCount:)` hands back `Data` objects that the Foundation runtime autoreleases. In a long loop on a
/// thread with no pool draining (the extension's worker queue) they pile up until the loop ends: reading a 300 MB file in 1 MiB pieces
/// peaked at about 300 MB of footprint, and a File Provider extension on iPhone is stopped by the system well before that. One pool per
/// piece keeps the peak at a few megabytes (measured on a Mac: 303 MB to 3 MB, same hash, same time). On Linux nothing piles up, so the
/// plain call is the right behaviour there and the pool's effect is not testable in this package.
@inline(__always)
public func inAutoreleasePool<T>(_ body: () throws -> T) rethrows -> T {
    #if canImport(ObjectiveC)
    return try autoreleasepool(invoking: body)
    #else
    return try body()
    #endif
}
