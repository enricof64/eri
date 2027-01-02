// SPDX-License-Identifier: MPL-2.0
// Desktop and Documents in ERI Files (docs/dev/eri-files-finder.md section 14): the portable rules. Invented data only.
import XCTest
@testable import ERIFilesCore

final class KnownFoldersTests: XCTestCase {
    let home = "/Users/nova"

    // MARK: the switch

    func testAnOlderSettingsFileDecodesAndTheSwitchIsOff() throws {
        let old = #"{"server":"https://files.example.org","device_name":"Mac","keep_downloaded":[],"allow_plain_http":false,"guard_limit":25}"#
        let s = try JSONDecoder().decode(SharedSettings.self, from: Data(old.utf8))
        XCTAssertNil(s.knownFolders)
        XCTAssertEqual(KnownFoldersOptions.from(settingsJSON: Data(old.utf8)), .off)
        XCTAssertFalse(KnownFoldersOptions.from(settingsJSON: Data(old.utf8)).enabled)
        XCTAssertEqual(KnownFoldersOptions.from(settingsJSON: nil), .off)
        XCTAssertEqual(KnownFoldersOptions.from(settingsJSON: Data("not json".utf8)), .off)
    }

    func testTheSwitchIsReadWithItsDefaults() throws {
        let on = #"{"server":"https://files.example.org","device_name":"Mac","keep_downloaded":[],"allow_plain_http":false,"guard_limit":25,"known_folders":{"enabled":true}}"#
        let o = KnownFoldersOptions.from(settingsJSON: Data(on.utf8))
        XCTAssertTrue(o.enabled); XCTAssertTrue(o.keepDownloaded); XCTAssertEqual(o.conflictingAgentLabels, [])
        let s = try JSONDecoder().decode(SharedSettings.self, from: Data(on.utf8))
        XCTAssertEqual(s.knownFolders?.enabled, true)
        // and it survives a round trip under its own key
        let back = try JSONEncoder().encode(s)
        XCTAssertEqual(KnownFoldersOptions.from(settingsJSON: back).enabled, true)
    }

    // MARK: which space

    func testDesktopGoesToTheOneOwnedPersonalSpaceOnly() {
        XCTAssertEqual(choosePersonalSpace([SpaceCandidate(name: "Team", kind: "team", role: .owner),
                                            SpaceCandidate(name: "Nova", kind: "personal", role: .owner)]), .chosen("Nova"))
        XCTAssertEqual(choosePersonalSpace([SpaceCandidate(name: "Team", kind: "team", role: .owner)]), SpaceChoice.none)
        XCTAssertEqual(choosePersonalSpace([SpaceCandidate(name: "Luna", kind: "personal", role: .viewer)]), .readOnly("Luna"))
        XCTAssertEqual(choosePersonalSpace([SpaceCandidate(name: "Nova B", kind: "personal", role: .owner),
                                            SpaceCandidate(name: "Nova A", kind: "personal", role: .owner)]), .several(["Nova A", "Nova B"]))
        XCTAssertEqual(choosePersonalSpace([SpaceCandidate(name: "Old", kind: nil, role: .owner)]), SpaceChoice.none, "an older server without kind: no guess")
    }

    func testTheFoldersAreFoundAtTheRootByNameAsTheServerComparesNames() {
        let kids = [Item(id: "d1", parent: Item.rootId, name: "desktop", isDir: true), Item(id: "f1", parent: Item.rootId, name: "Documents", isDir: false)]
        XCTAssertEqual(placeKnownFolder(.desktop, rootChildren: kids), .existing(id: "d1"))
        XCTAssertEqual(placeKnownFolder(.documents, rootChildren: kids), .blockedByFile(name: "Documents"))
        XCTAssertEqual(placeKnownFolder(.desktop, rootChildren: []), .create(name: "Desktop"))
    }

    func testPlacesFromTheBackendAndFirstMac() throws {
        let b = FakeBackend()
        XCTAssertTrue(isFirstMac(try knownFolderPlaces(b)))
        b.put(Item(id: "d1", parent: Item.rootId, name: "Desktop", isDir: true))
        b.put(Item(id: "x", parent: "d1", name: "Documents", isDir: true))   // not at the root: does not count
        let p = try knownFolderPlaces(b)
        XCTAssertEqual(p[.desktop], .existing(id: "d1"))
        XCTAssertEqual(p[.documents], .create(name: "Documents"))
        XCTAssertFalse(isFirstMac(p))
    }

    func testOnlyTheRootLevelFoldersAreKnownFolders() {
        XCTAssertTrue(isKnownFolderItem(Item(id: "a", parent: Item.rootId, name: "Desktop", isDir: true)))
        XCTAssertTrue(isKnownFolderItem(Item(id: "b", parent: Item.rootId, name: "DOCUMENTS", isDir: true)))
        XCTAssertFalse(isKnownFolderItem(Item(id: "c", parent: "a", name: "Desktop", isDir: true)), "a Desktop deeper in the space is an ordinary folder")
        XCTAssertFalse(isKnownFolderItem(Item(id: "d", parent: Item.rootId, name: "Desktop", isDir: false)))
    }

    // MARK: checks

    func allGood() -> KnownFoldersFacts {
        KnownFoldersFacts(featureEnabled: true, macOSMajor: 15, connected: true, space: .chosen("Nova"),
                          place: [.desktop: .create(name: "Desktop"), .documents: .create(name: "Documents")],
                          sameParent: .pass, sameVolume: .pass, noOtherProvider: .pass, systemCloudOff: .pass, noOtherAgent: .pass,
                          noSyncedFolder: .pass, datalessFiles: 0)
    }

    func testEverythingPassingHasNoBlocker() { XCTAssertEqual(knownFoldersBlockers(allGood()), []) }

    func testTheSwitchOffAndAnOldMacStopEverythingElse() {
        var f = allGood(); f.featureEnabled = false
        XCTAssertEqual(knownFoldersBlockers(f), [Blocker(.featureOff)])
        f = allGood(); f.macOSMajor = 14
        XCTAssertEqual(knownFoldersBlockers(f), [Blocker(.macOSTooOld)])
        f = allGood(); f.status = KnownFoldersStatus(state: .on, domain: "Nova")
        XCTAssertEqual(knownFoldersBlockers(f), [Blocker(.alreadyClaimed)])
        f.status = KnownFoldersStatus(state: .off, domain: "Nova")
        XCTAssertEqual(knownFoldersBlockers(f), [])
    }

    func testACheckThatCouldNotBeMadeBlocksLikeAFailure() {
        var f = allGood(); f.noSyncedFolder = .unknown; f.systemCloudOff = .fail; f.datalessFiles = nil
        XCTAssertEqual(knownFoldersBlockers(f), [Blocker(.systemCloud), Blocker(.syncedFolder, unknown: true), Blocker(.datalessFiles, unknown: true)])
        f = KnownFoldersFacts(featureEnabled: true, macOSMajor: 26, connected: true, space: .chosen("Nova"))   // nothing was checked
        XCTAssertEqual(knownFoldersBlockers(f).count, 7)
        XCTAssertTrue(knownFoldersBlockers(f).allSatisfy { $0.unknown })
    }

    func testSpaceAndPlaceProblemsBlock() {
        var f = allGood(); f.space = .several(["A", "B"]); f.connected = false
        f.place[.documents] = .blockedByFile(name: "Documents"); f.datalessFiles = 3; f.deletionsStopped = true
        XCTAssertEqual(knownFoldersBlockers(f).map(\.code), [.notConnected, .severalPersonalSpaces, .nameTakenByFile, .datalessFiles, .deletionsStopped])
    }

    func testPathsOverlapOnTheSameFolderInsideOrAbove() {
        XCTAssertTrue(pathsOverlap("/Users/nova/Desktop", "/Users/nova/Desktop/"))
        XCTAssertTrue(pathsOverlap("/Users/nova/desktop/Work", "/Users/nova/Desktop"), "APFS ignores case")
        XCTAssertTrue(pathsOverlap("/Users/nova", "/Users/nova/Documents"), "the home folder holds both")
        XCTAssertFalse(pathsOverlap("/Users/nova/Desktop2", "/Users/nova/Desktop"))
        XCTAssertFalse(pathsOverlap("/Users/nova/Pictures", "/Users/nova/Documents"))
    }

    func testTheFolderEngineListIsReadAndAnUnreadableListIsUnknown() {
        let list = Data(#"[{"dir":"/Users/nova/Desktop","space":"Nova","url":"https://files.example.org"},{"dir":"/Users/nova/Pictures"}]"#.utf8)
        XCTAssertEqual(syncedFolders(fromFoldersJSON: list), ["/Users/nova/Desktop", "/Users/nova/Pictures"])
        XCTAssertEqual(syncedFolderCheck(synced: syncedFolders(fromFoldersJSON: list), desktop: home + "/Desktop", documents: home + "/Documents"), .fail)
        XCTAssertEqual(syncedFolderCheck(synced: ["/Users/nova/Pictures"], desktop: home + "/Desktop", documents: home + "/Documents"), .pass)
        XCTAssertNil(syncedFolders(fromFoldersJSON: Data("{".utf8)))
        XCTAssertEqual(syncedFolderCheck(synced: nil, desktop: home + "/Desktop", documents: home + "/Documents"), .unknown)
    }

    func plist(_ d: [String: Any]) -> Data { try! PropertyListSerialization.data(fromPropertyList: d, format: .xml, options: 0) }

    func testALoginAgentThatKeepsDesktopInStepIsFound() {
        let bisync = plist(["Label": "org.example.folder-mirror", "ProgramArguments": ["/usr/local/bin/mirror", "--dir", "/Users/nova/Desktop", "--to", "remote:"]])
        let byHome = plist(["Label": "org.example.other", "ProgramArguments": ["/bin/sh", "-c", "mirror $HOME/Documents"]])
        let watch = plist(["Label": "org.example.w", "WatchPaths": ["~/Desktop"]])
        let unrelated = plist(["Label": "org.example.clock", "ProgramArguments": ["/usr/bin/true"]])
        let named = plist(["Label": "org.example.named", "Program": "/usr/bin/true"])
        XCTAssertEqual(launchAgentTouchesKnownFolders(plist: bisync, home: home, extraLabels: []), true)
        XCTAssertEqual(launchAgentTouchesKnownFolders(plist: byHome, home: home, extraLabels: []), true)
        XCTAssertEqual(launchAgentTouchesKnownFolders(plist: watch, home: home, extraLabels: []), true)
        XCTAssertEqual(launchAgentTouchesKnownFolders(plist: unrelated, home: home, extraLabels: []), false)
        XCTAssertEqual(launchAgentTouchesKnownFolders(plist: named, home: home, extraLabels: ["org.example.named"]), true, "a label from the local config")
        XCTAssertNil(launchAgentTouchesKnownFolders(plist: Data("nope".utf8), home: home, extraLabels: []))
        XCTAssertEqual(agentCheck(plists: [unrelated], home: home, extraLabels: []), .pass)
        XCTAssertEqual(agentCheck(plists: [unrelated, bisync], home: home, extraLabels: []), .fail)
        XCTAssertEqual(agentCheck(plists: [unrelated, Data("nope".utf8)], home: home, extraLabels: []), .unknown)
        XCTAssertEqual(agentCheck(plists: nil, home: home, extraLabels: []), .unknown)
        XCTAssertEqual(agentCheck(plists: [], home: home, extraLabels: []), .pass)
    }

    func testAFolderHeldElsewhereIsNotOrdinary() {
        XCTAssertEqual(ordinaryFolderCheck(resolved: "/Users/nova/Desktop", isSymlink: false, home: home), .pass)
        XCTAssertEqual(ordinaryFolderCheck(resolved: "/Users/nova/Library/CloudStorage/Other-Drive/Desktop", isSymlink: false, home: home), .fail)
        XCTAssertEqual(ordinaryFolderCheck(resolved: "/Users/nova/Library/Mobile Documents/x/Desktop", isSymlink: false, home: home), .fail)
        XCTAssertEqual(ordinaryFolderCheck(resolved: "/Users/nova/Desktop", isSymlink: true, home: home), .fail)
        XCTAssertEqual(ordinaryFolderCheck(resolved: nil, isSymlink: nil, home: home), .unknown)
    }

    // MARK: what is synced

    func testEntryPolicy() {
        XCTAssertEqual(entryPolicy(name: "Notes.txt", isPackage: false, isSymlink: false, isAlias: false, isDataless: false), .sync)
        XCTAssertEqual(entryPolicy(name: "Tool.app", isPackage: true, isSymlink: false, isAlias: false, isDataless: false), .keepLocal(.application))
        XCTAssertEqual(entryPolicy(name: "Trip.photoslibrary", isPackage: true, isSymlink: false, isAlias: false, isDataless: false), .keepLocal(.photoLibrary))
        XCTAssertEqual(entryPolicy(name: "Report.pages", isPackage: true, isSymlink: false, isAlias: false, isDataless: false), .sync, "a document bundle goes up as one folder")
        XCTAssertEqual(entryPolicy(name: "link", isPackage: false, isSymlink: true, isAlias: false, isDataless: false), .keepLocal(.symbolicLink))
        XCTAssertEqual(entryPolicy(name: "Project alias", isPackage: false, isSymlink: false, isAlias: true, isDataless: false), .syncWithNote(.alias))
        XCTAssertEqual(entryPolicy(name: "Big.mov", isPackage: false, isSymlink: false, isAlias: false, isDataless: true), .blocks(.dataless))
        var inv = KnownFoldersInventory()
        inv.add(.sync, size: 10); inv.add(.syncWithNote(.alias), size: 1); inv.add(.keepLocal(.application)); inv.add(.blocks(.dataless))
        XCTAssertEqual(inv.files, 2); XCTAssertEqual(inv.bytes, 11); XCTAssertEqual(inv.datalessCount, 1); XCTAssertEqual(inv.localOnly[.application], 1)
    }

    // MARK: the words

    func testTheClaimDialogDefaultsToCancelInBothLanguages() {
        var inv = KnownFoldersInventory(); inv.add(.sync); inv.add(.keepLocal(.application))
        for l in [UILang.en, .it] {
            let d = KnownFoldersText.claimDialog(space: "Nova", inventory: inv, isFirstMac: false, keepDownloaded: true, l)
            XCTAssertEqual(d.defaultButton, .cancel)
            XCTAssertFalse(d.bullets.isEmpty)
            XCTAssertTrue(d.body.contains("Nova"))
            XCTAssertTrue(d.body.contains("conflict"))
        }
        XCTAssertEqual(KnownFoldersText.claimDialog(space: "Nova", inventory: inv, isFirstMac: true, keepDownloaded: true, .it).cancel, "Annulla")
        XCTAssertEqual(KnownFoldersText.claimDialog(space: "Nova", inventory: inv, isFirstMac: true, keepDownloaded: true, .en).cancel, "Cancel")
        XCTAssertTrue(KnownFoldersText.claimDialog(space: "Nova", inventory: inv, isFirstMac: false, keepDownloaded: true, .en).body.contains("Nothing is deleted or overwritten"))
        XCTAssertTrue(KnownFoldersText.claimDialog(space: "Nova", inventory: inv, isFirstMac: true, keepDownloaded: true, .en).body.contains("1 items (apps"))
        let r = KnownFoldersText.releaseDialog(placeholders: 2, .en)
        XCTAssertEqual(r.defaultButton, .cancel); XCTAssertTrue(r.body.contains("2 files are not downloaded"))
        XCTAssertEqual(KnownFoldersText.releaseDialog(placeholders: 0, .it).defaultButton, .cancel)
    }

    func testEveryBlockerHasASentenceInBothLanguages() {
        for c in BlockerCode.allCases {
            for l in [UILang.en, .it] {
                XCTAssertFalse(KnownFoldersText.blocker(Blocker(c), l).isEmpty)
                XCTAssertFalse(KnownFoldersText.blocker(Blocker(c, unknown: true), l).isEmpty)
            }
        }
        XCTAssertEqual(UILang.from(["it-IT", "en"]), .it)
        XCTAssertEqual(UILang.from(["fr-FR", "it"]), .en)
        XCTAssertEqual(UILang.from([]), .en)
    }

    // MARK: the extension's rules

    func testDeletesInTheClaimedDomain() {
        let desk = Item(id: "d1", parent: Item.rootId, name: "Desktop", isDir: true)
        let file = Item(id: "f1", parent: "d1", name: "Notes.txt", isDir: false)
        let on = KnownFoldersStatus(state: .on, domain: "Nova")
        XCTAssertEqual(knownFolderDeleteRule(item: desk, domain: "Nova", status: on), .refuseFolder)
        XCTAssertEqual(knownFolderDeleteRule(item: file, domain: "Nova", status: on), .normal)
        XCTAssertEqual(knownFolderDeleteRule(item: desk, domain: "Team", status: on), .normal, "another domain is untouched")
        XCTAssertEqual(knownFolderDeleteRule(item: desk, domain: "Nova", status: nil), .normal)
        let leaving = KnownFoldersStatus(state: .releasing, domain: "Nova", releasedAt: 1)
        XCTAssertEqual(knownFolderDeleteRule(item: file, domain: "Nova", status: leaving), .hold)
        XCTAssertEqual(knownFolderDeleteRule(item: file, domain: "Nova", status: KnownFoldersStatus(state: .failed, domain: "Nova")), .normal)
    }

    func testKeepDownloadedIsTheTwoRootFoldersOfTheClaimedDomain() {
        let desk = Item(id: "d1", parent: Item.rootId, name: "Desktop", isDir: true)
        let deep = Item(id: "d2", parent: "x", name: "Desktop", isDir: true)
        let on = KnownFoldersStatus(state: .on, domain: "Nova")
        XCTAssertTrue(keepsKnownFolder(desk, domain: "Nova", status: on))
        XCTAssertFalse(keepsKnownFolder(deep, domain: "Nova", status: on))
        XCTAssertFalse(keepsKnownFolder(desk, domain: "Team", status: on))
        XCTAssertFalse(keepsKnownFolder(desk, domain: "Nova", status: KnownFoldersStatus(state: .on, domain: "Nova", keepDownloaded: false)))
    }

    func testOnlyOneDomainAdvertisesTheFoldersAndNoneWhenOff() {
        let spaces = [SpaceCandidate(name: "Nova", kind: "personal", role: .owner), SpaceCandidate(name: "Team", kind: "team", role: .owner)]
        XCTAssertNil(knownFoldersDomain(options: .off, status: nil, spaces: spaces))
        XCTAssertEqual(knownFoldersDomain(options: KnownFoldersOptions(enabled: true), status: nil, spaces: spaces), "Nova")
        // claimed earlier, switch now off: the domain keeps advertising them, so "Stop using" still works
        XCTAssertEqual(knownFoldersDomain(options: .off, status: KnownFoldersStatus(state: .on, domain: "Nova"), spaces: spaces), "Nova")
        XCTAssertNil(knownFoldersDomain(options: .off, status: KnownFoldersStatus(state: .failed, domain: "Nova"), spaces: spaces))
    }

    func testTheStatusFileRoundTrips() throws {
        let s = KnownFoldersStatus(state: .releasing, domain: "Nova", since: 10, keepDownloaded: true, error: nil, releasedAt: 20)
        let d = try JSONEncoder().encode(s)
        XCTAssertTrue(String(decoding: d, as: UTF8.self).contains("\"released_at\""))
        XCTAssertEqual(try JSONDecoder().decode(KnownFoldersStatus.self, from: d), s)
    }
}
