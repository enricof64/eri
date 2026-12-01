// SPDX-License-Identifier: AGPL-3.0-only
import AppIntents
import ERIChatShared

// UNVERIFIED on a device — SPEC §400 (docs/brain-assist/spec/0400-ios-chat-phone-tools-pdf-shortcuts.md). App Shortcuts that work in Siri,
// Spotlight and the Shortcuts app (and, once chosen there, the Action button). They live in the app target: no extension, no App
// Group (not available on the free Apple account). The intent runs in the app's own process (`openAppWhenRun`), hands the question
// to the Kotlin inbox (`ChatShortcutsKt`, app-ios-chat) and the chat screen opens a new chat with it.
// Siri phrases must contain the app name (`\(.applicationName)`) and cannot hold a free-text parameter: Siri asks for the question.
// Titles and phrases are translated in en.lproj / it.lproj (Localizable.strings, AppShortcuts.strings).

@available(iOS 16.0, *)
struct AskERIIntent: AppIntent {
    static var title: LocalizedStringResource = "Ask ERI"
    static var description = IntentDescription("Starts a new ERI chat with your question.")
    static var openAppWhenRun: Bool = true

    @Parameter(title: "Question", requestValueDialog: "What do you want to ask ERI?")
    var prompt: String

    @MainActor
    func perform() async throws -> some IntentResult {
        ChatShortcutsKt.askEri(prompt: prompt)
        return .result()
    }
}

@available(iOS 16.0, *)
struct NewERIChatIntent: AppIntent {
    static var title: LocalizedStringResource = "New ERI chat"
    static var description = IntentDescription("Opens ERI Chat on a new, empty chat.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        ChatShortcutsKt.startNewEriChat()
        return .result()
    }
}

@available(iOS 16.0, *)
struct ERIChatShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: AskERIIntent(),
            phrases: ["Ask \(.applicationName)", "Ask \(.applicationName) a question"],
            shortTitle: "Ask ERI",
            systemImageName: "bubble.left.and.text.bubble.right"
        )
        AppShortcut(
            intent: NewERIChatIntent(),
            phrases: ["New chat in \(.applicationName)", "Open \(.applicationName)"],
            shortTitle: "New chat",
            systemImageName: "square.and.pencil"
        )
    }
}
