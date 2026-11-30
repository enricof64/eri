// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "ERIWritingTools",
    defaultLocalization: "en",
    platforms: [.macOS(.v13)],
    targets: [
        // everything that does not need AppKit: the API client, the offline fallback, the diff, the Keychain
        .target(name: "WritingToolsCore", path: "Sources/WritingToolsCore", resources: [.process("Localizable.xcstrings")]),
        .executableTarget(name: "ERIWritingTools", dependencies: ["WritingToolsCore"], path: "Sources/ERIWritingTools", resources: [.process("Localizable.xcstrings")]),
        .testTarget(name: "WritingToolsCoreTests", dependencies: ["WritingToolsCore"], path: "Tests/WritingToolsCoreTests"),
    ]
)
