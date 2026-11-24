import SwiftUI
import ERIChatShared

@main
struct ERIChatApp: App {
    // APNs registration and notification taps (SPEC §460), apps/brain-ios/Shared/EriPush.swift
    @UIApplicationDelegateAdaptor(EriPushDelegate.self) private var pushDelegate

    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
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
