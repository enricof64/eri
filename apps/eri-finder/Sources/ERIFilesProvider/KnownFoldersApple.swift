// SPDX-License-Identifier: MPL-2.0
// Desktop and Documents in ERI Files, the extension's half (docs/dev/eri-files-finder.md section 14). macOS 15+ only; not on iOS (the
// known-folder API does not exist there). The portable rules are in ERIFilesCore/KnownFolders.swift.
//
// UNVERIFIED: the Swift spellings below (`NSFileProviderKnownFolderSupporting.getKnownFolderLocations`, `NSFileProviderKnownFolderLocations.Location`
// initialisers, `NSFileProviderKnownFolders` members) were written without the SDK header at hand. Step 1 of the Mac test plan (section 14.10)
// is to compile this file against Xcode 26.6 and correct any spelling; the behaviour described in the comments is what must be kept.
#if canImport(FileProvider) && os(macOS)
import FileProvider
import UniformTypeIdentifiers
import ERIFilesCore

extension ERIFilesExtension {
    /// The claim record the host wrote (`known-folders.json`), or nil. The extension applies the Desktop/Documents rules only in the domain it names.
    var knownFoldersStatus: KnownFoldersStatus? { state?.read(KnownFoldersStatus.fileName, as: KnownFoldersStatus.self) }

    /// Items that stay on THIS Mac only in the claimed domain (apps, photo libraries, symbolic links): the system keeps them in the domain folder
    /// and never hands them to us again. Outside the claimed domain nothing changes.
    func excludedFromSync(_ t: NSFileProviderItem) -> Bool {
        guard let s = knownFoldersStatus, s.holds(domain: domain.identifier.rawValue) else { return false }
        let isLink = t.contentType?.conforms(to: .symbolicLink) ?? false
        let isPackage = t.contentType?.conforms(to: .package) ?? false
        switch entryPolicy(name: t.filename, isPackage: isPackage, isSymlink: isLink, isAlias: false, isDataless: false) {
        case .keepLocal: return true
        default: return false
        }
    }
}

@available(macOS 15.0, *)
extension ERIFilesExtension: NSFileProviderKnownFolderSupporting {
    /// The system asks where Desktop and Documents live in this domain. Answered ONLY while the host's record says this domain is claiming or holds
    /// them: the host ran the checks and the person said yes. Any other caller (a system switch the person found without our checks) gets an
    /// error, so the two folders never move in without the checks of section 14.4.
    public func getKnownFolderLocations(_ knownFolders: NSFileProviderKnownFolders, completionHandler: @escaping (NSFileProviderKnownFolderLocations?, Error?) -> Void) {
        queue.async { [self] in
            guard let s = knownFoldersStatus, s.holds(domain: domain.identifier.rawValue), s.state != .releasing else {
                completionHandler(nil, NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError)); return
            }
            do {
                let places = try knownFolderPlaces(try need())
                let locs = NSFileProviderKnownFolderLocations()
                if knownFolders.contains(.desktop) { locs.desktopLocation = try location(places[.desktop]) }
                if knownFolders.contains(.documents) { locs.documentsLocation = try location(places[.documents]) }
                completionHandler(locs, nil)
            } catch { completionHandler(nil, mapError(error)) }
        }
    }
}

/// The root-level folder if the server has it (every Mac after the first: the Macs MERGE into one Desktop), else a new one under the root.
@available(macOS 15.0, *)
func location(_ p: KnownFolderPlace?) throws -> NSFileProviderKnownFolderLocations.Location {
    switch p {
    case let .existing(id)?: return NSFileProviderKnownFolderLocations.Location(existingItemIdentifier: NSFileProviderItemIdentifier(id))
    case let .create(name)?: return NSFileProviderKnownFolderLocations.Location(parentItemIdentifier: .rootContainer, filename: name)
    case .blockedByFile?, nil: throw BackendErrorCode.nameExists   // a FILE holds the name: not ours to move (section 14.4)
    }
}
#endif
