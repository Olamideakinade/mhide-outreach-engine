import Foundation
import Combine
import SwiftUI

enum APIError: LocalizedError {
    case invalidURL
    case unauthorized
    case serverError(Int, String)
    case decodingError(String)

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "Invalid cloud server URL."
        case .unauthorized:
            return "Dashboard passcode rejected. Check your passcode in Control."
        case .serverError(let code, let msg):
            return "Server error (\(code)): \(msg)"
        case .decodingError(let detail):
            return "Could not decode server response: \(detail)"
        }
    }
}

@MainActor
final class APIClient: ObservableObject {
    static let defaultBaseURL = "https://mhide-outreach-engine.onrender.com"

    @Published var baseURL: String {
        didSet { UserDefaults.standard.set(baseURL, forKey: "prospectra.baseURL") }
    }
    @Published var isAuthenticated: Bool = false
    @Published var lastSyncedAt: Date? = nil
    @Published var isLiveSyncing: Bool = false
    @Published var syncPulseCount: Int = 0
    @Published var latestOverview: OverviewResponse? = nil
    @Published var islandAlert: String? = nil

    private var passcode: String {
        KeychainStore.load(key: "dashboard_passcode") ?? ""
    }

    private let session: URLSession

    init() {
        let savedURL = UserDefaults.standard.string(forKey: "prospectra.baseURL") ?? Self.defaultBaseURL
        self.baseURL = savedURL
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 35
        config.timeoutIntervalForResource = 60
        self.session = URLSession(configuration: config)
        self.isAuthenticated = !(KeychainStore.load(key: "dashboard_passcode") ?? "").isEmpty
    }

    func signIn(url: String, passcode: String) async throws {
        let cleanURL = url.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let cleanPass = passcode.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanURL.isEmpty else {
            throw APIError.invalidURL
        }
        self.baseURL = cleanURL
        if !cleanPass.isEmpty {
            KeychainStore.save(cleanPass, key: "dashboard_passcode")
        } else {
            KeychainStore.delete(key: "dashboard_passcode")
        }
        do {
            let _: OverviewResponse = try await request("GET", path: "/overview", retries: 2)
            self.isAuthenticated = true
        } catch {
            KeychainStore.delete(key: "dashboard_passcode")
            self.isAuthenticated = false
            throw error
        }
    }

    func signOut() {
        KeychainStore.delete(key: "dashboard_passcode")
        self.isAuthenticated = false
    }

    // MARK: - Core Request with Render Cold-Start Retry

    func request<T: Decodable>(
        _ method: String,
        path: String,
        body: [String: Any]? = nil,
        retries: Int = 1
    ) async throws -> T {
        let cleanBase = baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: cleanBase + path) else {
            throw APIError.invalidURL
        }

        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if !passcode.isEmpty {
            req.setValue(passcode, forHTTPHeaderField: "X-Dashboard-Password")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }

        do {
            let (data, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse else {
                throw APIError.serverError(0, "No HTTP response")
            }
            if http.statusCode == 401 {
                self.isAuthenticated = false
                throw APIError.unauthorized
            }
            if (502...504).contains(http.statusCode), retries > 0 {
                try await Task.sleep(nanoseconds: 2_000_000_000)
                return try await request(method, path: path, body: body, retries: retries - 1)
            }
            guard (200...299).contains(http.statusCode) else {
                let text = String(data: data, encoding: .utf8) ?? "Unknown error"
                throw APIError.serverError(http.statusCode, String(text.prefix(180)))
            }
            do {
                return try JSONDecoder().decode(T.self, from: data)
            } catch {
                throw APIError.decodingError(error.localizedDescription)
            }
        } catch let err as APIError {
            throw err
        } catch {
            if retries > 0 {
                try await Task.sleep(nanoseconds: 1_500_000_000)
                return try await request(method, path: path, body: body, retries: retries - 1)
            }
            throw error
        }
    }

    func requestNoContent(_ method: String, path: String, body: [String: Any]? = nil) async throws {
        let cleanBase = baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: cleanBase + path) else { throw APIError.invalidURL }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if !passcode.isEmpty {
            req.setValue(passcode, forHTTPHeaderField: "X-Dashboard-Password")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse else { throw APIError.serverError(0, "No response") }
        if http.statusCode == 401 {
            self.isAuthenticated = false
            throw APIError.unauthorized
        }
        guard (200...299).contains(http.statusCode) else {
            let msg = String(data: data, encoding: .utf8) ?? "Error"
            throw APIError.serverError(http.statusCode, String(msg.prefix(180)))
        }
    }

    // MARK: - Domain Endpoints

    func fetchOverview() async throws -> OverviewResponse {
        isLiveSyncing = true
        defer { isLiveSyncing = false }
        let ov: OverviewResponse = try await request("GET", path: "/overview")
        latestOverview = ov
        lastSyncedAt = Date()
        syncPulseCount += 1
        return ov
    }

    func flashIsland(_ message: String) {
        withAnimation(.spring(response: 0.36, dampingFraction: 0.74)) {
            islandAlert = message
        }
        Task {
            try? await Task.sleep(nanoseconds: 2_400_000_000)
            withAnimation(.spring(response: 0.4, dampingFraction: 0.8)) {
                if islandAlert == message {
                    islandAlert = nil
                }
            }
        }
    }

    func fetchLeads(
        query: String = "",
        needBucket: String = "",
        whatsappOnly: Bool = false,
        telemetryFilter: String = "",
        limit: Int = 150
    ) async throws -> [LeadItem] {
        var items: [String] = ["limit=\(limit)"]
        if !query.isEmpty, let enc = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
            items.append("q=\(enc)")
        }
        if !needBucket.isEmpty { items.append("need_bucket=\(needBucket)") }
        if whatsappOnly { items.append("whatsapp_only=true") }
        if !telemetryFilter.isEmpty { items.append("telemetry_filter=\(telemetryFilter)") }
        return try await request("GET", path: "/leads?\(items.joined(separator: "&"))")
    }

    func fetchDMScript(leadId: Int) async throws -> DMScriptResponse {
        try await request("GET", path: "/assistant/leads/\(leadId)/dm-script")
    }

    func verifyWhatsApp(leadId: Int) async throws -> WhatsAppVerifyResponse {
        try await request("POST", path: "/leads/\(leadId)/verify-whatsapp")
    }

    func researchWebsite(leadId: Int) async throws -> ResearchWebsiteResponse {
        try await request("POST", path: "/leads/\(leadId)/research-website")
    }

    func fetchDrafts(state: String = "draft", limit: Int = 50) async throws -> [DraftSequenceItem] {
        let query = state.isEmpty ? "limit=\(limit)" : "state=\(state)&limit=\(limit)"
        return try await request("GET", path: "/drafts?\(query)")
    }

    func approveSequence(id: Int) async throws {
        try await requestNoContent("POST", path: "/sequences/\(id)/approve")
    }

    func discardSequence(id: Int) async throws {
        try await requestNoContent("POST", path: "/sequences/\(id)/discard")
    }

    func sendSequenceNow(id: Int) async throws {
        try await requestNoContent("POST", path: "/sequences/\(id)/send-now")
    }

    func regenerateLeadDrafts(leadId: Int) async throws {
        try await requestNoContent("POST", path: "/leads/\(leadId)/regenerate-drafts")
    }

    func editMessage(messageId: Int, subject: String, body: String) async throws {
        try await requestNoContent("PATCH", path: "/messages/\(messageId)", body: [
            "subject": subject,
            "body": body,
        ])
    }

    func fetchInbox(limit: Int = 50) async throws -> [InboxMessageItem] {
        try await request("GET", path: "/inbox?limit=\(limit)")
    }

    func sendInboxReply(messageId: Int, subject: String, body: String) async throws {
        try await requestNoContent("POST", path: "/inbox/\(messageId)/reply", body: [
            "subject": subject,
            "body": body,
        ])
    }

    func pollInboxNow() async throws {
        try await requestNoContent("POST", path: "/inbox/poll")
    }

    func runAutopilotNow() async throws {
        try await requestNoContent("POST", path: "/outreach/autopilot/run-now")
    }

    func updateRuntime(_ patch: [String: Any]) async throws {
        try await requestNoContent("PATCH", path: "/settings/runtime", body: patch)
    }

    func updateAutopilot(_ patch: [String: Any]) async throws {
        try await requestNoContent("PATCH", path: "/outreach/autopilot", body: patch)
    }

    func fetchSuppression() async throws -> [SuppressionItem] {
        try await request("GET", path: "/suppression")
    }

    func addSuppression(value: String, type: String) async throws {
        try await requestNoContent("POST", path: "/suppression", body: [
            "value": value,
            "entry_type": type,
            "reason": "Blocked from Prospectra iOS",
        ])
    }

    func fetchDailyMission() async throws -> DailyMissionResponse {
        try await request("GET", path: "/mission/today")
    }

    func triggerRadarScan() async throws {
        try await requestNoContent("POST", path: "/radar/scan")
    }

    func markRadarStatus(id: String, status: String) async throws {
        try await requestNoContent("POST", path: "/radar/\(id)/status?status=\(status)")
    }
}
