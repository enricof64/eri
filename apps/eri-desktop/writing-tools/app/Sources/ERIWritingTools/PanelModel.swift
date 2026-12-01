// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import SwiftUI
import WritingToolsCore

@MainActor
final class PanelModel: ObservableObject {
    enum Phase: Equatable { case idle, loading, done, failed(String) }

    @Published var original = ""
    @Published var result = ""
    @Published var action: WritingAction?
    @Published var phase: Phase = .idle
    @Published var note: String?            // e.g. «used the local model»
    var canPasteBack = true                  // false: only the clipboard is possible (no Accessibility permission)

    /// set by the controller
    var onAccept: ((String) -> Void)?
    var onClose: (() -> Void)?

    private var task: Task<Void, Never>?
    private var tone: String?

    func start(text: String, canPasteBack: Bool) {
        cancel()
        original = text; result = ""; action = nil; phase = .idle; note = nil
        self.canPasteBack = canPasteBack
    }

    func run(_ a: WritingAction) {
        cancel()
        guard !original.isEmpty else { return }
        action = a; phase = .loading; note = nil
        let client = TransformClient(config: Preferences.clientConfig())
        let text = original
        task = Task { [weak self] in
            do {
                let r = try await client.transform(a, text: text)
                guard let self, !Task.isCancelled else { return }
                self.result = r.text
                self.note = r.usedFallback ? L("The ERI server did not answer: used the local model.") : nil
                self.phase = .done
            } catch is CancellationError {
                return
            } catch {
                guard let self, !Task.isCancelled else { return }
                self.phase = .failed(error.localizedDescription)
            }
        }
    }

    func retry() { if let a = action { run(a) } }

    func cancel() { task?.cancel(); task = nil; if phase == .loading { phase = .idle } }

    func accept() { if phase == .done { onAccept?(result) } }

    func reject() { cancel(); onClose?() }
}
