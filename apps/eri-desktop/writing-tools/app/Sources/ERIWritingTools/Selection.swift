// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import ApplicationServices

/// Reads the selection of the frontmost app and pastes a result back, preserving the clipboard.
///
/// Reading: Cmd+C is posted to the frontmost app (needs the Accessibility permission). Pasting: the result is put
/// on the clipboard and Cmd+V is posted; the previous clipboard (every item, every type) is restored afterwards.
/// Without the permission nothing is posted: the panel still works on text from the Services menu, and Accept
/// leaves the result on the clipboard.
@MainActor
final class SelectionBridge {
    struct Saved { var items: [[NSPasteboard.PasteboardType: Data]] }

    static var trusted: Bool { AXIsProcessTrusted() }

    static func askForAccessibility() {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
    }

    static func save(_ pb: NSPasteboard = .general) -> Saved {
        Saved(items: (pb.pasteboardItems ?? []).map { item in
            var m: [NSPasteboard.PasteboardType: Data] = [:]
            for t in item.types { if let d = item.data(forType: t) { m[t] = d } }
            return m
        })
    }

    static func restore(_ s: Saved, _ pb: NSPasteboard = .general) {
        pb.clearContents()
        let items = s.items.map { m -> NSPasteboardItem in
            let i = NSPasteboardItem()
            for (t, d) in m { i.setData(d, forType: t) }
            return i
        }
        if !items.isEmpty { pb.writeObjects(items) }
    }

    /// Copies the selection with Cmd+C. Returns nil when nothing was selected or the permission is missing.
    static func copySelection() async -> (text: String, saved: Saved)? {
        guard trusted else { askForAccessibility(); return nil }
        let pb = NSPasteboard.general
        let saved = save(pb)
        pb.clearContents()
        let mark = pb.changeCount
        postKey(8, flags: .maskCommand)                       // C
        for _ in 0..<20 {                                     // up to ~1 s for the app to answer
            try? await Task.sleep(nanoseconds: 50_000_000)
            if pb.changeCount != mark, let s = pb.string(forType: .string), !s.isEmpty { return (s, saved) }
        }
        restore(saved, pb)
        return nil
    }

    /// Puts `text` on the clipboard, pastes it into `app`, then restores the previous clipboard.
    /// Returns false when it could only leave the result on the clipboard (no Accessibility permission).
    @discardableResult
    static func paste(_ text: String, into app: NSRunningApplication?, restoring saved: Saved?) async -> Bool {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
        guard trusted else { return false }
        app?.activate()
        try? await Task.sleep(nanoseconds: 200_000_000)
        postKey(9, flags: .maskCommand)                       // V
        try? await Task.sleep(nanoseconds: 400_000_000)       // let the app read the clipboard before it is swapped back
        if let saved { restore(saved, pb) }
        return true
    }

    static func postKey(_ code: CGKeyCode, flags: CGEventFlags) {
        let src = CGEventSource(stateID: .combinedSessionState)
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: down)
            e?.flags = flags
            e?.post(tap: .cghidEventTap)
        }
    }
}
