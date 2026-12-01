// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

/// The actions of the panel's chips. `translateEN` / `translateIT` are one API action (`translate`) with a target language.
public enum WritingAction: String, CaseIterable, Identifiable, Sendable {
    case correct, rewrite, formal, shorter, friendlier, summarize, translateEN, translateIT

    public var id: String { rawValue }

    /// The `action` the server expects.
    public var apiAction: String {
        switch self {
        case .translateEN, .translateIT: return "translate"
        default: return rawValue
        }
    }

    public var targetLang: String? {
        switch self {
        case .translateEN: return "en"
        case .translateIT: return "it"
        default: return nil
        }
    }

    public var title: String {
        switch self {
        case .correct: return String(localized: "Fix spelling", bundle: .module)
        case .rewrite: return String(localized: "Rewrite", bundle: .module)
        case .formal: return String(localized: "More formal", bundle: .module)
        case .shorter: return String(localized: "Shorter", bundle: .module)
        case .friendlier: return String(localized: "Friendlier", bundle: .module)
        case .summarize: return String(localized: "Summarize", bundle: .module)
        case .translateEN: return String(localized: "To English", bundle: .module)
        case .translateIT: return String(localized: "To Italian", bundle: .module)
        }
    }

    public var symbol: String {
        switch self {
        case .correct: return "checkmark.circle"
        case .rewrite: return "pencil.and.outline"
        case .formal: return "briefcase"
        case .shorter: return "arrow.down.right.and.arrow.up.left"
        case .friendlier: return "face.smiling"
        case .summarize: return "list.bullet"
        case .translateEN, .translateIT: return "globe"
        }
    }
}
