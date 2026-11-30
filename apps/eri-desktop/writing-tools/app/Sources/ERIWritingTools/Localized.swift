import Foundation

/// A localized UI string from this target's String Catalog (Localizable.xcstrings: en, it).
func L(_ key: String.LocalizationValue) -> String { String(localized: key, bundle: .module) }
