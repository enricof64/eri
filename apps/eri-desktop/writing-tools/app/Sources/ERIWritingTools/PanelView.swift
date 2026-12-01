// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WritingToolsCore

struct PanelView: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            chips
            content
            if let note = model.note {
                Label(note, systemImage: "wifi.slash").font(.caption).foregroundStyle(.secondary)
            }
            footer
        }
        .padding(16)
        .frame(width: 640, height: 440)
        .background(.regularMaterial)
    }

    private var header: some View {
        HStack {
            Image(systemName: "sparkles").foregroundStyle(.tint)
            Text("ERI Writing Tools").font(.headline)
            Spacer()
            Button { model.reject() } label: { Image(systemName: "xmark.circle.fill") }
                .buttonStyle(.plain).foregroundStyle(.secondary).help(L("Close (Esc)"))
        }
    }

    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(WritingAction.allCases) { a in
                    Button { model.run(a) } label: {
                        Label(a.title, systemImage: a.symbol).font(.callout)
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .background(Capsule().fill(model.action == a ? Color.accentColor.opacity(0.25) : Color.primary.opacity(0.08)))
                            .overlay(Capsule().stroke(model.action == a ? Color.accentColor : .clear, lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    @ViewBuilder private var content: some View {
        switch model.phase {
        case .idle:
            column(L("Selected text"), highlight(model.original, ops: nil, mark: .none))
        case .loading:
            ZStack {
                column(L("Selected text"), highlight(model.original, ops: nil, mark: .none)).opacity(0.35)
                VStack(spacing: 8) {
                    ProgressView()
                    Text(L("Thinking…")).font(.callout).foregroundStyle(.secondary)
                    Button(L("Cancel")) { model.cancel() }.keyboardShortcut(.cancelAction)
                }
            }
        case .failed(let message):
            VStack(alignment: .leading, spacing: 8) {
                Label(message, systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                column(L("Selected text"), highlight(model.original, ops: nil, mark: .none))
            }
        case .done:
            let ops = wordDiff(model.original, model.result)
            HStack(alignment: .top, spacing: 12) {
                column(L("Before"), highlight(model.original, ops: ops, mark: .removed))
                column(L("After"), highlight(model.result, ops: ops, mark: .added))
            }
        }
    }

    private var footer: some View {
        HStack {
            if !model.canPasteBack, model.phase == .done {
                Text(L("Accept copies the result: allow Accessibility to paste it for you."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button(L("Reject")) { model.reject() }.keyboardShortcut(.cancelAction)
            Button(L("Retry")) { model.retry() }.disabled(model.action == nil || model.phase == .loading)
            Button(model.canPasteBack ? L("Accept") : L("Accept and copy")) { model.accept() }
                .keyboardShortcut(.defaultAction).disabled(model.phase != .done)
        }
    }

    private func column(_ title: String, _ body: AttributedString) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            ScrollView { Text(body).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(8) }
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.05)))
        }
    }

    enum Mark { case none, removed, added }

    /// `ops` nil = plain text; otherwise the side of the diff `mark` is shown with its changes highlighted.
    private func highlight(_ plain: String, ops: [DiffOp]?, mark: Mark) -> AttributedString {
        guard let ops else { return AttributedString(plain) }
        var out = AttributedString()
        for op in ops {
            switch (op, mark) {
            case (.same(let s), _): out += AttributedString(s)
            case (.removed(let s), .removed):
                var a = AttributedString(s); a.backgroundColor = Color.red.opacity(0.28); a.strikethroughStyle = .single; out += a
            case (.added(let s), .added):
                var a = AttributedString(s); a.backgroundColor = Color.green.opacity(0.3); out += a
            default: break
            }
        }
        return out
    }
}
