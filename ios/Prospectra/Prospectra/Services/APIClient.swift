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

    // Lightweight in-memory Campaign Studio cache (instant open + silent background refresh)
    var cachedCampaigns: [CampaignItem] = []
    var cachedPresets: PresetsResponse? = nil
    var cachedRecentJobs: [JobStatusResponse] = []
    var cachedCampaignsAt: Date? = nil
    var cachedLeadsByFilter: [String: [LeadItem]] = [:]
    var cachedOpportunityPages: [String: OpportunityQueueResponse] = [:]

    func invalidateOpportunityCache() {
        cachedOpportunityPages.removeAll()
        cachedLeadsByFilter.removeAll()
    }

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

    // MARK: - Core Request with Render Cold-Start & Deploy Retry

    private static func sanitizeErrorMessage(statusCode: Int, raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = trimmed.lowercased()
        if lower.contains("<!doctype") || lower.contains("<html") || lower.contains("<head") {
            if (502...504).contains(statusCode) {
                return "Cloud engine is waking up or finishing an update — tap Retry in a moment."
            }
            return "Temporary cloud gateway response (\(statusCode)) — please retry."
        }
        if let data = trimmed.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let detail = obj["detail"] as? String, !detail.isEmpty {
            return detail
        }
        return trimmed.isEmpty ? "Unexpected response (\(statusCode))" : String(trimmed.prefix(180))
    }

    func request<T: Decodable>(
        _ method: String,
        path: String,
        body: [String: Any]? = nil,
        retries: Int? = nil
    ) async throws -> T {
        let remainingRetries = retries ?? (method.uppercased() == "GET" ? 3 : 1)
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
            if (502...504).contains(http.statusCode), remainingRetries > 0 {
                let delayNs: UInt64 = remainingRetries >= 3 ? 2_200_000_000 : (remainingRetries == 2 ? 3_800_000_000 : 5_500_000_000)
                try await Task.sleep(nanoseconds: delayNs)
                return try await request(method, path: path, body: body, retries: remainingRetries - 1)
            }
            guard (200...299).contains(http.statusCode) else {
                let text = String(data: data, encoding: .utf8) ?? ""
                throw APIError.serverError(
                    http.statusCode,
                    Self.sanitizeErrorMessage(statusCode: http.statusCode, raw: text)
                )
            }
            do {
                return try JSONDecoder().decode(T.self, from: data)
            } catch {
                throw APIError.decodingError(error.localizedDescription)
            }
        } catch let err as APIError {
            throw err
        } catch {
            if remainingRetries > 0 {
                try await Task.sleep(nanoseconds: 2_000_000_000)
                return try await request(method, path: path, body: body, retries: remainingRetries - 1)
            }
            throw error
        }
    }

    func requestNoContent(_ method: String, path: String, body: [String: Any]? = nil, retries: Int = 2) async throws {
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
        if (502...504).contains(http.statusCode), retries > 0 {
            try await Task.sleep(nanoseconds: 2_500_000_000)
            try await requestNoContent(method, path: path, body: body, retries: retries - 1)
            return
        }
        guard (200...299).contains(http.statusCode) else {
            let msg = String(data: data, encoding: .utf8) ?? ""
            throw APIError.serverError(
                http.statusCode,
                Self.sanitizeErrorMessage(statusCode: http.statusCode, raw: msg)
            )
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
        sort: String = "",
        limit: Int = 150
    ) async throws -> [LeadItem] {
        var items: [String] = ["limit=\(limit)"]
        if !query.isEmpty, let enc = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
            items.append("q=\(enc)")
        }
        if !needBucket.isEmpty { items.append("need_bucket=\(needBucket)") }
        if whatsappOnly { items.append("whatsapp_only=true") }
        if !telemetryFilter.isEmpty { items.append("telemetry_filter=\(telemetryFilter)") }
        if !sort.isEmpty { items.append("sort=\(sort)") }
        let cacheKey = items.joined(separator: "&")
        let res: [LeadItem] = try await request("GET", path: "/leads?\(cacheKey)")
        cachedLeadsByFilter[cacheKey] = res
        return res
    }

    func fetchOpportunityQueue(
        bucket: String = "priority",
        sourceCategory: String = "all",
        query: String = "",
        whatsappOnly: Bool = false,
        limit: Int = 25,
        offset: Int = 0
    ) async throws -> OpportunityQueueResponse {
        var items: [String] = [
            "bucket=\(bucket)",
            "limit=\(limit)",
            "offset=\(offset)",
        ]
        if !sourceCategory.isEmpty && sourceCategory != "all" {
            items.append("source_category=\(sourceCategory)")
        }
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty, let enc = trimmed.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
            items.append("q=\(enc)")
        }
        if whatsappOnly { items.append("whatsapp_only=true") }
        let cacheKey = items.joined(separator: "&")
        let res: OpportunityQueueResponse = try await request("GET", path: "/opportunities/queue?\(cacheKey)")
        if offset == 0 {
            cachedOpportunityPages[cacheKey] = res
        }
        return res
    }

    func quickSendEmail(
        leadId: Int?,
        toEmail: String,
        subject: String,
        body: String
    ) async throws -> QuickSendEmailResponse {
        var payload: [String: Any] = [
            "to_email": toEmail.trimmingCharacters(in: .whitespacesAndNewlines),
            "subject": subject.trimmingCharacters(in: .whitespacesAndNewlines),
            "body": body.trimmingCharacters(in: .whitespacesAndNewlines),
        ]
        if let leadId { payload["lead_id"] = leadId }
        let res: QuickSendEmailResponse = try await request("POST", path: "/email/quick-send", body: payload, retries: 1)
        invalidateOpportunityCache()
        return res
    }

    func fetchDMScript(leadId: Int) async throws -> DMScriptResponse {
        try await request("GET", path: "/assistant/leads/\(leadId)/dm-script")
    }

    func fetchMultichannelScripts(leadId: Int) async throws -> MultichannelScriptsResponse {
        try await request("GET", path: "/assistant/leads/\(leadId)/multichannel")
    }

    func regenerateMultichannelScripts(leadId: Int) async throws -> MultichannelScriptsResponse {
        try await request("POST", path: "/assistant/leads/\(leadId)/multichannel/regenerate")
    }

    func fetchIntelligenceCard(leadId: Int) async throws -> IntelligenceCardResponse {
        try await request("GET", path: "/leads/\(leadId)/intelligence")
    }

    func refreshIntelligenceCard(leadId: Int) async throws -> IntelligenceCardResponse {
        let res: IntelligenceCardResponse = try await request("POST", path: "/leads/\(leadId)/intelligence/refresh?use_gemini=true")
        invalidateOpportunityCache()
        return res
    }

    func setLeadLanguage(leadId: Int, languageCode: String, regenerate: Bool = true) async throws -> LeadLanguageResponse {
        let res: LeadLanguageResponse = try await request("POST", path: "/leads/\(leadId)/language", body: [
            "language_code": languageCode,
            "regenerate": regenerate,
        ])
        invalidateOpportunityCache()
        return res
    }

    func verifyWhatsApp(leadId: Int) async throws -> WhatsAppVerifyResponse {
        let res: WhatsAppVerifyResponse = try await request("POST", path: "/leads/\(leadId)/verify-whatsapp")
        invalidateOpportunityCache()
        return res
    }

    func researchWebsite(leadId: Int) async throws -> ResearchWebsiteResponse {
        let res: ResearchWebsiteResponse = try await request("POST", path: "/leads/\(leadId)/research-website")
        invalidateOpportunityCache()
        return res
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
        invalidateOpportunityCache()
    }

    func approveLeadToQueue(leadId: Int) async throws {
        try await requestNoContent("POST", path: "/leads/\(leadId)/approve-to-queue")
        invalidateOpportunityCache()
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

    func classifyInboxReply(messageId: Int) async throws -> InboxClassificationResponse {
        try await request("POST", path: "/inbox/\(messageId)/classify")
    }

    func sendInboxReply(messageId: Int, subject: String, body: String) async throws {
        try await requestNoContent("POST", path: "/inbox/\(messageId)/reply", body: [
            "subject": subject,
            "body": body,
        ])
    }

    func pollInboxNow() async throws {
        try await requestNoContent("POST", path: "/outreach/poll-inbox")
    }

    func deleteInboxMessage(id: Int) async throws {
        try await requestNoContent("DELETE", path: "/inbox/\(id)")
    }

    func bulkInboxAction(ids: [Int], action: String) async throws {
        try await requestNoContent("POST", path: "/inbox/bulk-action", body: [
            "message_ids": ids,
            "action": action,
        ])
    }

    func bulkDiscardSequences(ids: [Int], deletePermanently: Bool = true) async throws {
        try await requestNoContent("POST", path: "/sequences/bulk-discard", body: [
            "sequence_ids": ids,
            "delete_permanently": deletePermanently,
        ])
    }

    func bulkApproveSequences(ids: [Int]) async throws {
        try await requestNoContent("POST", path: "/sequences/bulk-approve", body: [
            "sequence_ids": ids,
        ])
    }

    func bulkSuppressSequences(drafts: [DraftSequenceItem]) async throws {
        // Suppress every checked recipient email cleanly (works on both live Render & local)
        for d in drafts {
            if let em = d.recipientEmail?.trimmingCharacters(in: .whitespacesAndNewlines), !em.isEmpty {
                try? await addSuppression(value: em, type: "email")
            }
        }
        let ids = drafts.map(\.sequenceId)
        if !ids.isEmpty {
            if (try? await requestNoContent("POST", path: "/sequences/bulk-suppress", body: ["sequence_ids": ids])) == nil {
                try await bulkDiscardSequences(ids: ids, deletePermanently: true)
            }
        }
    }

    func deleteLead(id: Int) async throws {
        try await requestNoContent("DELETE", path: "/leads/\(id)")
        invalidateOpportunityCache()
    }

    func bulkDeleteLeads(ids: [Int]) async throws {
        try await requestNoContent("POST", path: "/leads/bulk-action", body: [
            "lead_ids": ids,
            "action": "delete_and_block",
            "protect_approved_and_sent": false,
        ])
        invalidateOpportunityCache()
    }

    func bulkSuppressLeads(leads: [LeadItem]) async throws {
        for lead in leads {
            if let em = lead.primaryEmail?.trimmingCharacters(in: .whitespacesAndNewlines), !em.isEmpty {
                try? await addSuppression(value: em, type: "email")
            } else if let dom = lead.rootDomain?.trimmingCharacters(in: .whitespacesAndNewlines), !dom.isEmpty {
                try? await addSuppression(value: dom, type: "domain")
            }
        }
        let ids = leads.map(\.id)
        if !ids.isEmpty {
            if (try? await requestNoContent("POST", path: "/leads/bulk-suppress", body: ["lead_ids": ids])) == nil {
                try await bulkDeleteLeads(ids: ids)
            }
        }
        invalidateOpportunityCache()
    }

    func deleteSuppression(id: Int) async throws {
        try await requestNoContent("DELETE", path: "/suppression/\(id)")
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

    func runInstantHunt(freshMarket: Bool = false) async throws -> InstantHuntResponse {
        let suffix = freshMarket ? "?fresh_market=true" : ""
        return try await request("POST", path: "/hunt/instant\(suffix)", retries: 1)
    }

    func markRadarStatus(id: String, status: String) async throws {
        try await requestNoContent("POST", path: "/radar/\(id)/status?status=\(status)")
    }

    func fetchSearchProvider() async throws -> SearchProviderStatusResponse {
        try await request("GET", path: "/settings/search-provider")
    }

    func updateSearchProvider(provider: String, apiKey: String) async throws {
        try await requestNoContent("PATCH", path: "/settings/search-provider", body: [
            "provider": provider,
            "api_key": apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        ])
    }

    func testSearchProviders() async throws -> SearchProviderTestResponse {
        try await request("POST", path: "/settings/search-provider/test", retries: 1)
    }

    // MARK: - Campaigns & Self-Serve Generation Studio

    func fetchPresets() async throws -> PresetsResponse {
        let res: PresetsResponse = try await request("GET", path: "/presets")
        cachedPresets = res
        return res
    }

    func fetchCampaigns() async throws -> [CampaignItem] {
        let res: [CampaignItem] = try await request("GET", path: "/campaigns")
        cachedCampaigns = res
        cachedCampaignsAt = Date()
        return res
    }

    func fetchMailboxes() async throws -> MailboxesResponse {
        try await request("GET", path: "/settings/mailboxes")
    }

    func saveExtraMailbox(
        email: String,
        appPassword: String,
        label: String,
        dailyCap: Int,
        testConnection: Bool = true
    ) async throws -> MailboxSaveResponse {
        let body: [String: Any] = [
            "email": email.trimmingCharacters(in: .whitespacesAndNewlines),
            "app_password": appPassword.replacingOccurrences(of: " ", with: "").trimmingCharacters(in: .whitespacesAndNewlines),
            "label": label.trimmingCharacters(in: .whitespacesAndNewlines),
            "daily_cap": dailyCap,
            "enabled": true,
            "test_connection": testConnection,
        ]
        return try await request("POST", path: "/settings/mailboxes", body: body, retries: 0)
    }

    func toggleExtraMailbox(email: String, enabled: Bool) async throws -> MailboxToggleResponse {
        let enc = email.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? email
        return try await request(
            "PATCH",
            path: "/settings/mailboxes/\(enc)/toggle",
            body: ["enabled": enabled],
            retries: 0
        )
    }

    func testMailbox(email: String) async throws -> MailboxConnectionResult {
        let enc = email.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? email
        return try await request("POST", path: "/settings/mailboxes/\(enc)/test", retries: 0)
    }

    func deleteExtraMailbox(email: String) async throws {
        let enc = email.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? email
        try await requestNoContent("DELETE", path: "/settings/mailboxes/\(enc)")
    }

    func createCampaign(
        cityPresetKey: String? = nil,
        nicheKey: String,
        sources: [String]? = nil,
        dailyCap: Int = 15,
        reviewMode: Bool = true,
        customName: String? = nil
    ) async throws -> CampaignItem {
        var body: [String: Any] = [
            "niche_key": nicheKey,
            "sources": sources ?? ["overpass", "search_api"],
            "daily_cap": dailyCap,
            "review_mode": reviewMode,
        ]
        if let cityPresetKey, !cityPresetKey.isEmpty {
            body["city_preset_key"] = cityPresetKey
        }
        if let customName, !customName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            body["name"] = customName.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return try await request("POST", path: "/campaigns", body: body)
    }

    func deleteCampaign(id: Int, protectApproved: Bool = true) async throws {
        try await requestNoContent("DELETE", path: "/campaigns/\(id)?protect_approved=\(protectApproved ? "true" : "false")")
    }

    func clearUnapprovedCampaigns() async throws {
        try await requestNoContent("POST", path: "/campaigns/bulk-action", body: [
            "action": "delete_unapproved_campaigns",
            "campaign_ids": []
        ])
    }

    func startCampaignPipeline(campaignId: Int, discoverLimit: Int = 25, useCache: Bool = false) async throws -> JobLaunchResponse {
        try await request("POST", path: "/campaigns/\(campaignId)/pipeline-jobs", body: [
            "discover_limit": discoverLimit,
            "use_pagespeed": false,
            "use_cache": useCache
        ])
    }

    func startCampaignStep(campaignId: Int, step: String) async throws -> JobLaunchResponse {
        try await request("POST", path: "/campaigns/\(campaignId)/jobs/\(step)")
    }

    func fetchJobStatus(jobId: String) async throws -> JobStatusResponse {
        try await request("GET", path: "/jobs/\(jobId)")
    }

    func fetchRecentJobs(limit: Int = 8) async throws -> [JobStatusResponse] {
        let res: [JobStatusResponse] = try await request("GET", path: "/jobs?limit=\(limit)")
        cachedRecentJobs = res
        return res
    }

    // MARK: - Phase 8: Unified Follow-Up Tracking & WhatsApp Sent Confirmation

    func fetchFollowups(scope: String = "active", limit: Int = 40, offset: Int = 0) async throws -> FollowupListResponse {
        try await request("GET", path: "/followups?scope=\(scope)&limit=\(limit)&offset=\(offset)")
    }

    func confirmManualOutreachSent(
        leadId: Int,
        channel: String,
        body: String,
        subject: String? = nil,
        scheduleFollowupDays: Int? = nil,
        followupNote: String? = nil
    ) async throws -> ManualSentConfirmResponse {
        var payload: [String: Any] = [
            "channel": channel,
            "body": body,
        ]
        if let subject { payload["subject"] = subject }
        if let scheduleFollowupDays { payload["schedule_followup_days"] = scheduleFollowupDays }
        if let followupNote { payload["followup_note"] = followupNote }
        let res: ManualSentConfirmResponse = try await request(
            "POST",
            path: "/leads/\(leadId)/outreach/confirm-sent",
            body: payload,
            retries: 0
        )
        invalidateOpportunityCache()
        return res
    }

    func updateOutreachOutcome(
        leadId: Int,
        outcome: String,
        channel: String? = nil,
        replyText: String? = nil,
        note: String? = nil,
        lossReason: String? = nil,
        nextAction: String? = nil,
        nextActionChannel: String? = nil,
        nextActionDueAt: String? = nil
    ) async throws -> OutreachOutcomeResponse {
        var payload: [String: Any] = ["outcome": outcome]
        if let channel { payload["channel"] = channel }
        if let replyText, !replyText.isEmpty { payload["reply_text"] = replyText }
        if let note, !note.isEmpty { payload["note"] = note }
        if let lossReason, !lossReason.isEmpty { payload["loss_reason"] = lossReason }
        if let nextAction, !nextAction.isEmpty { payload["next_action"] = nextAction }
        if let nextActionChannel { payload["next_action_channel"] = nextActionChannel }
        if let nextActionDueAt { payload["next_action_due_at"] = nextActionDueAt }
        let res: OutreachOutcomeResponse = try await request(
            "POST",
            path: "/leads/\(leadId)/outreach/outcome",
            body: payload,
            retries: 0
        )
        invalidateOpportunityCache()
        return res
    }

    func fetchLeadTimeline(leadId: Int, limit: Int = 40, offset: Int = 0) async throws -> LeadTimelineResponse {
        try await request("GET", path: "/leads/\(leadId)/timeline?limit=\(limit)&offset=\(offset)")
    }

    func scheduleFollowup(
        leadId: Int,
        channel: String,
        dueAt: String? = nil,
        note: String = ""
    ) async throws -> FollowupSingleResponse {
        var payload: [String: Any] = ["channel": channel, "note": note]
        if let dueAt { payload["due_at"] = dueAt }
        return try await request("POST", path: "/leads/\(leadId)/followups", body: payload, retries: 0)
    }

    func updateFollowup(
        leadId: Int,
        followupId: String,
        action: String,
        dueAt: String? = nil,
        note: String? = nil
    ) async throws -> FollowupSingleResponse {
        var payload: [String: Any] = ["action": action]
        if let dueAt { payload["due_at"] = dueAt }
        if let note { payload["note"] = note }
        return try await request("PATCH", path: "/leads/\(leadId)/followups/\(followupId)", body: payload, retries: 0)
    }
}
