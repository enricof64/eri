// SPDX-License-Identifier: MPL-2.0
import UIKit
import Social
import ImageIO
import UniformTypeIdentifiers

// SPEC §470: «Share to ERI Chat / Note / Task» from any app. ONE source for the three extensions: which app it serves is the
// `ERIShareApp` key of the extension's Info.plist (chat | note | task).
//
// An extension cannot open its app and has about 120 MB, so it does no networking and no Kotlin: it writes what was shared into the
// App Group container, `Inbox/<app>/<uuid>/` (the files first, `manifest.json` last and atomically), and the app picks the folder up
// when it comes to the front (`AppGroupInbox` in apps/brain-android/core/network, iosMain). The manifest's shape and what each app
// does with it live in Kotlin (`ShareInbox`, commonMain, unit-tested). UNVERIFIED on a device: the App Group needs the paid account.
//
// Without the App Group (a build with no ERI_APPLE_TEAM) `containerURL` is nil: the sheet then says so and nothing is lost silently.

final class ShareViewController: SLComposeServiceViewController {
    private static let groupId = "group.io.github.enricof64.eri"
    // Same defaults as the server (FILE_MAX_COUNT / FILE_MAX_BYTES) and `AttachmentRules` in
    // apps/brain-android/core/chatui (Attachments.kt). An extension cannot read the server's own limits, so a raised limit
    // still has to be raised here; the app checks again against the server's real ones.
    // ERI Files (spec 1017) sets four optional keys in its Info.plist (ERIShareFiles, ERIShareKeepOriginals, ERIShareMaxFiles,
    // ERIShareMaxFileMB); without them these are the chat values, so the other three extensions behave exactly as before.
    private static func plistInt(_ key: String, _ fallback: Int) -> Int { (Bundle.main.object(forInfoDictionaryKey: key) as? NSNumber)?.intValue ?? fallback }
    private static let maxFiles = plistInt("ERIShareMaxFiles", 5)
    private static let maxFileBytes: Int64 = Int64(plistInt("ERIShareMaxFileMB", 50)) * 1024 * 1024
    private static let maxImageSide = 2048

    private var app: String { (Bundle.main.object(forInfoDictionaryKey: "ERIShareApp") as? String) ?? "chat" }
    /// Chat takes files; so does Files (spec 1017). Note and Task take text and links only.
    private var wantsFiles: Bool { (Bundle.main.object(forInfoDictionaryKey: "ERIShareFiles") as? Bool) ?? (app == "chat") }
    /// Files keeps pictures as they are (original format and size); chat re-encodes them to a 2048 px JPEG for the server.
    private var keepOriginals: Bool { (Bundle.main.object(forInfoDictionaryKey: "ERIShareKeepOriginals") as? Bool) ?? false }
    private var appName: String { (Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String) ?? "ERI" }

    override func presentationAnimationDidFinish() {
        title = appName
        placeholder = NSLocalizedString(app == "chat" ? "share.placeholder.chat" : (app == "files" ? "share.placeholder.files" : "share.placeholder.other"), comment: "")
    }

    override func isContentValid() -> Bool { true }
    override func configurationItems() -> [Any]! { [] }

    override func didSelectPost() {
        guard let root = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: Self.groupId) else {
            fail(NSLocalizedString("share.unavailable", comment: ""))
            return
        }
        let folder = root.appendingPathComponent("Inbox/\(app)/\(UUID().uuidString)", isDirectory: true)
        do { try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true) }
        catch { fail(NSLocalizedString("share.failed", comment: "")); return }

        let typed = (contentText ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        var texts: [String] = []
        var urls: [String] = []
        var files: [ManifestFile] = []
        var tooLarge = 0
        var tooMany = 0
        var unsupported = 0
        var subject: String?
        let lock = NSLock()
        let group = DispatchGroup()

        let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        for item in items {
            if subject == nil, let t = item.attributedTitle?.string.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty { subject = t }
            for provider in item.attachments ?? [] {
                group.enter()
                load(provider, into: folder, wantsFiles: wantsFiles) { result in
                    lock.lock()
                    switch result {
                    case .text(let s): texts.append(s)
                    case .url(let s): urls.append(s)
                    case .file(let f):
                        if files.count < Self.maxFiles { files.append(f) }
                        else { tooMany += 1; try? FileManager.default.removeItem(at: folder.appendingPathComponent(f.file)) }
                    case .tooLarge: tooLarge += 1
                    case .unsupported: unsupported += 1
                    case .none: break
                    }
                    lock.unlock()
                    group.leave()
                }
            }
        }

        group.notify(queue: .main) {
            // nothing is dropped silently: say what was left out and send nothing, so the person can share again
            if tooLarge > 0 || tooMany > 0 {
                try? FileManager.default.removeItem(at: folder)
                self.fail(NSLocalizedString(tooLarge > 0 ? "share.toolarge" : "share.toomany", comment: ""))
                return
            }
            // Note and Task take no files: say so rather than save the typed text and lose the attachment without a word
            if unsupported > 0 {
                try? FileManager.default.removeItem(at: folder)
                self.fail(NSLocalizedString("share.nofiles", comment: ""))
                return
            }
            // a link that the text already contains is not repeated
            let extra = urls.filter { u in !texts.contains(where: { $0.contains(u) }) }
            var shared = (texts + extra).joined(separator: "\n")
            var note: String?
            if self.app == "chat" {
                note = typed.isEmpty ? nil : typed
            } else if !typed.isEmpty {
                // Note and Task have no prompt: what the person typed leads (it becomes the task's title / the note's first line)
                shared = shared.isEmpty ? typed : typed + "\n\n" + shared
            }
            if shared.isEmpty && files.isEmpty && note == nil {
                try? FileManager.default.removeItem(at: folder)
                self.fail(NSLocalizedString("share.empty", comment: ""))
                return
            }
            let manifest = Manifest(v: 1, app: self.app, createdAt: Int64(Date().timeIntervalSince1970),
                                    text: shared.isEmpty ? nil : shared, subject: subject, note: note, files: files)
            do {
                let data = try JSONEncoder().encode(manifest)
                try data.write(to: folder.appendingPathComponent("manifest.json"), options: .atomic)
                self.extensionContext?.completeRequest(returningItems: [], completionHandler: nil)
            } catch {
                try? FileManager.default.removeItem(at: folder)
                self.fail(NSLocalizedString("share.failed", comment: ""))
            }
        }
    }

    // MARK: manifest (the Kotlin `ShareManifest`)

    private struct ManifestFile: Encodable { let file: String; let name: String; let mime: String?; let size: Int64? }
    private struct Manifest: Encodable {
        let v: Int; let app: String; let createdAt: Int64
        let text: String?; let subject: String?; let note: String?; let files: [ManifestFile]
    }

    private enum Loaded { case text(String), url(String), file(ManifestFile), tooLarge, unsupported, none }

    // MARK: reading one shared item

    private func load(_ p: NSItemProvider, into folder: URL, wantsFiles: Bool, done: @escaping (Loaded) -> Void) {
        let has = { (t: UTType) in p.hasItemConformingToTypeIdentifier(t.identifier) }
        if has(.fileURL) || (wantsFiles && (has(.image) || has(.pdf))) {
            if wantsFiles { loadFile(p, into: folder, done: done) } else { done(.unsupported) }
        } else if has(.url) {
            p.loadItem(forTypeIdentifier: UTType.url.identifier, options: nil) { v, _ in
                if let u = v as? URL { done(u.isFileURL ? .none : .url(u.absoluteString)) } else { done(.none) }
            }
        } else if has(.plainText) {
            p.loadItem(forTypeIdentifier: UTType.plainText.identifier, options: nil) { v, _ in
                let s = (v as? String) ?? (v as? NSAttributedString)?.string ?? ""
                let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
                done(t.isEmpty ? .none : .text(t))
            }
        } else if wantsFiles && has(.data) {
            loadFile(p, into: folder, done: done)
        } else {
            done(.none)
        }
    }

    private func loadFile(_ p: NSItemProvider, into folder: URL, done: @escaping (Loaded) -> Void) {
        let type = [UTType.image, .pdf, .data].first { p.hasItemConformingToTypeIdentifier($0.identifier) } ?? .data
        // the URL given to this callback dies when it returns: the copy is made inside it
        p.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, _ in
            guard let url = url else { done(.none); return }
            let isImage = type == .image
            var name = Self.safeName(p.suggestedName.map { $0 + (url.pathExtension.isEmpty ? "" : "." + url.pathExtension) } ?? url.lastPathComponent)
            let stored = "\(UUID().uuidString.prefix(8))-\(name)"
            var dest = folder.appendingPathComponent(stored)
            do {
                if isImage, !self.keepOriginals, let jpeg = Self.jpeg(of: url) {
                    // the server takes JPEG at most 2048 px (HEIC is not accepted): the same recipe as the in-app photo picker
                    name = (name as NSString).deletingPathExtension + ".jpg"
                    dest = folder.appendingPathComponent("\(UUID().uuidString.prefix(8))-\(name)")
                    try jpeg.write(to: dest, options: .atomic)
                } else {
                    // the size is read BEFORE the copy: a 1.5 GB video must not fill the App Group just to be refused later
                    // (an image is exempt: it is shrunk to a 2048 px JPEG above)
                    if let bytes = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value, bytes > Self.maxFileBytes {
                        done(.tooLarge)
                        return
                    }
                    try FileManager.default.copyItem(at: url, to: dest)
                }
                let size = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? NSNumber)?.int64Value
                let mime = UTType(filenameExtension: dest.pathExtension)?.preferredMIMEType
                done(.file(ManifestFile(file: dest.lastPathComponent, name: name, mime: mime, size: size)))
            } catch {
                done(.none)
            }
        }
    }

    /// JPEG, at most `maxImageSide` on the long side, decoded as a thumbnail (a 48 MP photo never becomes a full bitmap: 120 MB limit).
    private static func jpeg(of url: URL) -> Data? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxImageSide,
        ]
        guard let img = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        return UIImage(cgImage: img).jpegData(compressionQuality: 0.85)
    }

    private static func safeName(_ raw: String) -> String {
        let last = raw.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init) ?? raw
        let clean = last.unicodeScalars.map { $0.value < 32 || $0.value == 127 || $0 == "\"" ? "_" : String($0) }.joined()
            .trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        return String((clean.isEmpty ? "shared" : clean).prefix(120))
    }

    private func fail(_ message: String) {
        let alert = UIAlertController(title: appName, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: NSLocalizedString("share.ok", comment: ""), style: .default) { _ in
            self.extensionContext?.cancelRequest(withError: NSError(domain: "io.github.enricof64.eri.share", code: 1))
        })
        present(alert, animated: true)
    }
}
