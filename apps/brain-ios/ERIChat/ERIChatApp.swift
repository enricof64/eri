// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import ERIChatShared

@main
struct ERIChatApp: App {
    // APNs registration and notification taps (SPEC §460), apps/brain-ios/Shared/EriPush.swift
    @UIApplicationDelegateAdaptor(EriPushDelegate.self) private var pushDelegate
    init() { WidgetBridge.start() }   // SPEC 471: reloads the widget when the Kotlin side writes a new snapshot

    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
                // SPEC 471: `eri-chat://new` and `eri-chat://voice` from the widget
                .onOpenURL { url in _ = ChatShortcutsKt.handleChatLink(url: url.absoluteString) }
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-chat) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
