// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import ERITaskShared

@main
struct ERITaskApp: App {
    // APNs registration and notification taps (SPEC §460), apps/brain-ios/Shared/EriPush.swift
    @UIApplicationDelegateAdaptor(EriPushDelegate.self) private var pushDelegate

    init() {
        // Early on purpose: a tap on a reminder that launches the app is delivered to the notification delegate (SPEC 401).
        MainViewControllerKt.installReminders()
        WidgetBridge.start()   // SPEC 471: reloads the widget when the Kotlin side writes a new snapshot
    }

    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
                // SPEC 471: `eri-task://new` and `eri-task://task/<id>` from the widget
                .onOpenURL { url in _ = MainViewControllerKt.handleTaskLink(url: url.absoluteString) }
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-task) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
