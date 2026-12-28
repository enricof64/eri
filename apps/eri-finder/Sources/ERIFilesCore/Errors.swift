// SPDX-License-Identifier: MPL-2.0
import Foundation

/// What the system should be told, independent of Apple's types (the Apple layer maps each to an `NSFileProviderError`).
public enum ProviderFailure: Equatable, Sendable {
    case serverUnreachable        // offline, transport: the system retries
    case noSuchItem
    case disconnectDomain         // forbidden: the token is revoked or the space is no longer shared. Nothing is deleted.
    case refreshThenRetry         // changed: the item moved on while it was fetched
    case insufficientSpace        // io: disk full
    case cannotSynchronize
    case nameRefused              // the name is taken or not allowed: the person renames
}

public func failure(for code: BackendErrorCode) -> ProviderFailure {
    switch code {
    case .offline, .transport: return .serverUnreachable
    case .notFound, .notAFile: return .noSuchItem
    case .forbidden: return .disconnectDomain
    case .changed, .stale: return .refreshThenRetry
    case .io, .noSpace: return .insufficientSpace
    case .nameExists, .invalidName: return .nameRefused
    default: return .cannotSynchronize
    }
}
