// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

public struct ClientConfig: Sendable {
    public var server: String          // https://<your ERI address>; empty = offline only
    public var token: String?
    public var localURL: String        // OpenAI-compatible server on this Mac (llama.cpp of the recovery kit)
    public var localModel: String
    public var timeout: TimeInterval

    public init(server: String, token: String?, localURL: String = "http://127.0.0.1:8181",
                localModel: String = "qwen-local", timeout: TimeInterval = 120) {
        self.server = server; self.token = token; self.localURL = localURL
        self.localModel = localModel; self.timeout = timeout
    }
}

public struct TransformResult: Equatable, Sendable {
    public var text: String
    public var model: String
    public var tokens: Int
    public var usedFallback: Bool
}

public enum TransformError: Error, LocalizedError, Equatable {
    case refused(Int, String)      // the server answered and said no: 401, 413, 422, 429...
    case unreachable(String)       // no server and no local model
    case empty

    public var errorDescription: String? {
        switch self {
        case .refused(let c, let m): return c == 401 ? String(localized: "The token was refused. Check it in Settings.", bundle: .module) : m
        case .unreachable(let why): return why
        case .empty: return String(localized: "The model returned no text. Try again.", bundle: .module)
        }
    }
}

/// Same API as `eri-text`: the ERI server first; if it does not answer (no connection, timeout, HTTP 5xx) the
/// local OpenAI-compatible server with the same prompt. A refusal (401, 413, 422, 429) is never retried locally.
public struct TransformClient: Sendable {
    public var config: ClientConfig
    var session: URLSession

    public init(config: ClientConfig, session: URLSession = .shared) {
        self.config = config; self.session = session
    }

    public func transform(_ action: WritingAction, text: String, tone: String? = nil) async throws -> TransformResult {
        var why = String(localized: "No ERI server is configured.", bundle: .module)
        if let url = endpoint(), let token = config.token, !token.isEmpty {
            do {
                return try await online(url, token: token, action: action, text: text, tone: tone)
            } catch let e as TransformError {
                throw e
            } catch is CancellationError {
                throw CancellationError()
            } catch let e as URLError where e.code == .cancelled {
                throw CancellationError()
            } catch let e as FallbackReason {
                why = e.message
            } catch {
                why = String(localized: "The ERI server does not answer.", bundle: .module)
            }
        } else if config.token?.isEmpty ?? true, endpoint() != nil {
            why = String(localized: "No token is set.", bundle: .module)
        }
        return try await local(action, text: text, tone: tone, why: why)
    }

    // MARK: online

    struct FallbackReason: Error { let message: String }

    func endpoint() -> URL? {
        let s = config.server.trimmingCharacters(in: .whitespaces)
        guard !s.isEmpty else { return nil }
        return URL(string: s.hasSuffix("/") ? String(s.dropLast()) + "/v1/text/transform" : s + "/v1/text/transform")
    }

    func online(_ url: URL, token: String, action: WritingAction, text: String, tone: String?) async throws -> TransformResult {
        var body: [String: Any] = ["action": action.apiAction, "text": text]
        if let l = action.targetLang { body["target_lang"] = l }
        if let t = tone, !t.isEmpty, action == .rewrite { body["tone"] = t }
        var req = URLRequest(url: url, timeoutInterval: config.timeout)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let data: Data, resp: URLResponse
        do { (data, resp) = try await session.data(for: req) }
        catch let e as URLError where e.code == .cancelled { throw CancellationError() }
        catch { throw FallbackReason(message: String(localized: "The ERI server does not answer.", bundle: .module)) }
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        if code == 200 {
            guard let t = obj?["text"] as? String, !t.isEmpty else { throw TransformError.empty }
            return TransformResult(text: t, model: obj?["model"] as? String ?? "", tokens: obj?["tokens"] as? Int ?? 0,
                                   usedFallback: false)
        }
        if code >= 500 || code == 0 { throw FallbackReason(message: String(localized: "The ERI server is unavailable (HTTP \(code)).", bundle: .module)) }
        let msg = ((obj?["error"] as? [String: Any])?["message"] as? String) ?? "HTTP \(code)"
        throw TransformError.refused(code, msg)
    }

    // MARK: offline

    public static func systemPrompt(_ action: WritingAction, tone: String?) -> String {
        var op = Prompts.operations[action.apiAction] ?? ""
        var rule = Prompts.langRuleSame
        if action.apiAction == "translate" {
            op = op.replacingOccurrences(of: "{lang}", with: action.targetLang == "it" ? "Italian" : "English")
            rule = Prompts.langRuleTranslate
        }
        if let t = tone, !t.isEmpty, action == .rewrite { op += " Target tone: \(t)." }
        return Prompts.common.replacingOccurrences(of: "{op}", with: op).replacingOccurrences(of: "{lang_rule}", with: rule)
    }

    func local(_ action: WritingAction, text: String, tone: String?, why: String) async throws -> TransformResult {
        let base = config.localURL.trimmingCharacters(in: .whitespaces)
        guard let url = URL(string: base.hasSuffix("/") ? String(base.dropLast()) + "/v1/chat/completions" : base + "/v1/chat/completions") else {
            throw TransformError.unreachable(why)
        }
        let body: [String: Any] = [
            "model": config.localModel, "temperature": 0.2, "stream": false,
            "chat_template_kwargs": ["enable_thinking": false],
            "messages": [["role": "system", "content": Self.systemPrompt(action, tone: tone)],
                         ["role": "user", "content": "<text>\n\(text)\n</text>"]],
        ]
        var req = URLRequest(url: url, timeoutInterval: config.timeout)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let data: Data, resp: URLResponse
        do { (data, resp) = try await session.data(for: req) }
        catch let e as URLError where e.code == .cancelled { throw CancellationError() }
        catch { throw TransformError.unreachable(String(localized: "\(why) No local model answers on \(base).", bundle: .module)) }
        guard (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let msg = ((obj["choices"] as? [[String: Any]])?.first?["message"] as? [String: Any]),
              let raw = msg["content"] as? String else {
            throw TransformError.unreachable(String(localized: "\(why) The local model failed too.", bundle: .module))
        }
        let out = Self.clean(raw, original: text)
        guard !out.isEmpty else { throw TransformError.empty }
        return TransformResult(text: out, model: config.localModel, tokens: 0, usedFallback: true)
    }

    /// Drop an echoed `<text>` envelope; keep the selection's own leading/trailing whitespace.
    public static func clean(_ raw: String, original: String) -> String {
        var t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if !original.contains("<text>"), t.hasPrefix("<text>"), t.hasSuffix("</text>") {
            t = String(t.dropFirst(6).dropLast(7)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        if t.isEmpty { return "" }
        let lead = String(original.prefix(while: { $0.isWhitespace }))
        let trail = String(original.reversed().prefix(while: { $0.isWhitespace }).reversed())
        return lead + t + trail
    }
}
