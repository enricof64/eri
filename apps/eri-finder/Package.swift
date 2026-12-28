// swift-tools-version:5.9
// SPDX-License-Identifier: MPL-2.0
// ERI Files in Finder (docs/dev/eri-files-finder.md).
//   ERIFilesCore      portable Swift (Foundation only): item model, paging, change anchors, capabilities, error kinds, domain naming,
//                     a fake backend. Builds and tests on Linux and on the Mac: `swift test`.
//   ERIFilesProvider  the Apple side (NSFileProviderReplicatedExtension). Everything in it is inside `#if canImport(FileProvider)`, so on
//                     Linux the target is empty. Compiled for macOS and iOS with Xcode 26.6 (docs/dev/eri-files-finder.md section 7).
import PackageDescription

let package = Package(
    name: "ERIFinder",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: [
        .library(name: "ERIFilesCore", targets: ["ERIFilesCore"]),
        .library(name: "ERIFilesProvider", targets: ["ERIFilesProvider"]),
    ],
    targets: [
        .target(name: "ERIFilesCore"),
        .target(name: "ERIFilesProvider", dependencies: ["ERIFilesCore"]),
        .testTarget(name: "ERIFilesCoreTests", dependencies: ["ERIFilesCore"]),
    ]
)
