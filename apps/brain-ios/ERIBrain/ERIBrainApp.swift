import SwiftUI
import ERIBrainShared

@main
struct ERIBrainApp: App {
    var body: some Scene {
        WindowGroup {
            ComposeView()
                .ignoresSafeArea(.all)
                // `brain://…` links (a pairing invitation, a shortcut, a notification later): the Kotlin router decides what they open
                .onOpenURL { url in
                    _ = MainViewControllerKt.handleBrainLink(url: url.absoluteString)
                }
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-brain) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
