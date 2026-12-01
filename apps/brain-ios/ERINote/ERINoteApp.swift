// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import ERINoteShared

@main
struct ERINoteApp: App {
    // APNs registration and notification taps (SPEC §460), apps/brain-ios/Shared/EriPush.swift
    @UIApplicationDelegateAdaptor(EriPushDelegate.self) private var pushDelegate
    init() { WidgetBridge.start() }   // SPEC 471: reloads the widget when the Kotlin side writes a new snapshot

    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
                // SPEC 471: `eri-note://new` and `eri-note://note/<id>` from the widget
                .onOpenURL { url in _ = MainViewControllerKt.handleNoteLink(url: url.absoluteString) }
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-note) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
