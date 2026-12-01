// SPDX-License-Identifier: AGPL-3.0-only
import AppIntents
import ERIBrainShared

// UNVERIFIED — never compiled (SPEC §230, design doc 2026-11-16-ios-brain-app.md, phase 1 of the Assist).
// Two App Shortcuts that work in Siri, Spotlight, the Shortcuts app and, once chosen there, the Action button.
// They live in the app target (no extension, no shared storage) and only open the app on a screen: the Kotlin router
// turns `brain://eri` into «the chat tab, a new chat» and `brain://today` into «Today».
// Siri phrases must contain the app name (`\(.applicationName)`).
// In the Xcode project by default (generate-xcodeproj.rb); ERI_SHORTCUTS=0 leaves it out if a mistake here stops the first build.

@available(iOS 16.0, *)
struct TalkToERIIntent: AppIntent {
    static var title: LocalizedStringResource = "Talk to ERI"
    static var description = IntentDescription("Opens ERI Brain on a new chat.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        _ = MainViewControllerKt.handleBrainLink(url: "brain://eri")
        return .result()
    }
}

@available(iOS 16.0, *)
struct OpenTodayIntent: AppIntent {
    static var title: LocalizedStringResource = "Today in ERI"
    static var description = IntentDescription("Opens today's agenda and tasks.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        _ = MainViewControllerKt.handleBrainLink(url: "brain://today")
        return .result()
    }
}

@available(iOS 16.0, *)
struct ERIBrainShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: TalkToERIIntent(),
            phrases: ["Talk to \(.applicationName)", "Ask \(.applicationName)"],
            shortTitle: "Talk to ERI",
            systemImageName: "waveform"
        )
        AppShortcut(
            intent: OpenTodayIntent(),
            phrases: ["Open \(.applicationName) today", "What is on \(.applicationName) today"],
            shortTitle: "Today",
            systemImageName: "sun.max"
        )
    }
}
