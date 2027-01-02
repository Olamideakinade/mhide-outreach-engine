import Foundation

// MARK: - Overview & Telemetry

struct OverviewResponse: Codable {
    let status: RuntimeStatus
    let autopilot: AutopilotStatus
    let funnel: FunnelCounts
    let accuracyMetrics: AccuracyMetrics?
    let warmSignals: [WarmSignalItem]?
    let recentLogs: [ActivityLogItem]?

    enum CodingKeys: String, CodingKey {
        case status, autopilot, funnel
        case accuracyMetrics = "accuracy_metrics"
        case warmSignals = "warm_signals"
        case recentLogs = "recent_logs"
    }
}

struct WarmSignalItem: Codable, Identifiable {
    let leadId: Int
    let businessName: String
    let city: String
    let countryCode: String?
    let primaryEmail: String?
    let whatsappUrl: String?
    let auditViews: Int
    let emailOpens: Int
    let signalLabel: String
    let engagedAt: String?
    let suggestedFollowup: String

    var id: Int { leadId }

    enum CodingKeys: String, CodingKey {
        case city
        case leadId = "lead_id"
        case businessName = "business_name"
        case countryCode = "country_code"
        case primaryEmail = "primary_email"
        case whatsappUrl = "whatsapp_url"
        case auditViews = "audit_views"
        case emailOpens = "email_opens"
        case signalLabel = "signal_label"
        case engagedAt = "engaged_at"
        case suggestedFollowup = "suggested_followup"
    }
}

struct RuntimeStatus: Codable {
    let dryRun: Bool
    let reviewMode: Bool
    let dailyCap: Int
    let primaryDailyCap: Int?
    let extraMailboxesCap: Int?
    let activeMailboxCount: Int?
    let sentToday: Int
    let globalPause: Bool
    let pauseDentists: Bool?
    let circuitBreakerTripped: Bool
    let circuitBreakerReason: String?
    let senderEmail: String
    let openTrackingMode: String?
    let openTrackingEnabled: Bool?
    let offerSummary: String?

    enum CodingKeys: String, CodingKey {
        case dryRun = "dry_run"
        case reviewMode = "review_mode"
        case dailyCap = "daily_cap"
        case primaryDailyCap = "primary_daily_cap"
        case extraMailboxesCap = "extra_mailboxes_cap"
        case activeMailboxCount = "active_mailbox_count"
        case sentToday = "sent_today"
        case globalPause = "global_pause"
        case pauseDentists = "pause_dentists"
        case circuitBreakerTripped = "circuit_breaker_tripped"
        case circuitBreakerReason = "circuit_breaker_reason"
        case senderEmail = "sender_email"
        case openTrackingMode = "open_tracking_mode"
        case openTrackingEnabled = "open_tracking_enabled"
        case offerSummary = "offer_summary"
    }
}

struct AutopilotStatus: Codable {
    let enabled: Bool
    let intervalMinutes: Int?
    let autoReplenish: Bool?
    let autoCreateCampaigns: Bool?
    let autoApproveClean: Bool?
    let lastRunAt: String?

    enum CodingKeys: String, CodingKey {
        case enabled
        case intervalMinutes = "interval_minutes"
        case autoReplenish = "auto_replenish"
        case autoCreateCampaigns = "auto_create_campaigns"
        case autoApproveClean = "auto_approve_clean"
        case lastRunAt = "last_run_at"
    }
}

struct FunnelCounts: Codable {
    let campaigns: Int
    let found: Int
    let hot: Int
    let warm: Int
    let verifiedEmails: Int
    let draftsWaiting: Int
    let approvedActive: Int
    let sentTotal: Int
    let replied: Int
    let won: Int
    let bounced: Int
    let suppressed: Int

    enum CodingKeys: String, CodingKey {
        case campaigns, found, hot, warm, replied, won, bounced, suppressed
        case verifiedEmails = "verified_emails"
        case draftsWaiting = "drafts_waiting"
        case approvedActive = "approved_active"
        case sentTotal = "sent_total"
    }
}

struct AccuracyMetrics: Codable {
    let verifiedBusinesses: Int
    let sitesWorking: Int
    let sitesTempUnavailable: Int
    let sitesConfirmedOffline: Int
    let sitesNoWebsite: Int
    let verifiedPublicEmails: Int
    let unverifiedEmails: Int
    let qualHot: Int
    let qualWarm: Int
    let qualCold: Int
    let qualRejected: Int
    let qualNeedsReview: Int

    enum CodingKeys: String, CodingKey {
        case verifiedBusinesses = "verified_businesses"
        case sitesWorking = "sites_working"
        case sitesTempUnavailable = "sites_temp_unavailable"
        case sitesConfirmedOffline = "sites_confirmed_offline"
        case sitesNoWebsite = "sites_no_website"
        case verifiedPublicEmails = "verified_public_emails"
        case unverifiedEmails = "unverified_emails"
        case qualHot = "qual_hot"
        case qualWarm = "qual_warm"
        case qualCold = "qual_cold"
        case qualRejected = "qual_rejected"
        case qualNeedsReview = "qual_needs_review"
    }
}

struct ActivityLogItem: Codable, Identifiable {
    let id: Int
    let eventType: String
    let detail: String?
    let logDate: String?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, detail
        case eventType = "event_type"
        case logDate = "log_date"
        case createdAt = "created_at"
    }
}

// MARK: - Leads

struct LeadItem: Codable, Identifiable {
    let id: Int
    let campaignId: Int?
    let businessName: String
    let nicheKey: String
    let city: String
    let countryCode: String
    let timezone: String?
    let phone: String?
    let websiteUrl: String?
    let rootDomain: String?
    let socialUrl: String?
    let primaryEmail: String?
    let status: String
    let needScore: Int?
    let needBucket: String
    let identityStatus: String?
    let identityConfidence: Double?
    let qualificationLabel: String?
    let websiteStatus: String?
    let existenceStatus: String?
    let availabilityStatus: String?
    let opportunityType: String?
    let detectedLanguage: String?
    let whatsappCapable: Bool?
    let whatsappStatus: String?
    let whatsappE164: String?
    let whatsappUrl: String?
    let googleRating: Double?
    let googleReviewCount: Int?
    let verificationStatus: String?
    let verificationLabel: String?
    let identityEvidence: [String]?
    let identityConflicts: [String]?
    let servicesFound: [String]?
    let source: String?
    let sourceCategory: String?
    let sourceLabel: String?
    let preferredChannel: String?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, city, phone, status
        case campaignId = "campaign_id"
        case businessName = "business_name"
        case nicheKey = "niche_key"
        case countryCode = "country_code"
        case timezone
        case websiteUrl = "website_url"
        case rootDomain = "root_domain"
        case socialUrl = "social_url"
        case primaryEmail = "primary_email"
        case needScore = "need_score"
        case needBucket = "need_bucket"
        case identityStatus = "identity_status"
        case identityConfidence = "identity_confidence"
        case qualificationLabel = "qualification_label"
        case websiteStatus = "website_status"
        case existenceStatus = "existence_status"
        case availabilityStatus = "availability_status"
        case opportunityType = "opportunity_type"
        case detectedLanguage = "detected_language"
        case whatsappCapable = "whatsapp_capable"
        case whatsappStatus = "whatsapp_status"
        case whatsappE164 = "whatsapp_e164"
        case whatsappUrl = "whatsapp_url"
        case googleRating = "google_rating"
        case googleReviewCount = "google_review_count"
        case verificationStatus = "verification_status"
        case verificationLabel = "verification_label"
        case identityEvidence = "identity_evidence"
        case identityConflicts = "identity_conflicts"
        case servicesFound = "services_found"
        case source
        case sourceCategory = "source_category"
        case sourceLabel = "source_label"
        case preferredChannel = "preferred_channel"
        case createdAt = "created_at"
    }
}

struct DMScriptResponse: Codable {
    let leadId: Int
    let businessName: String
    let script: String
    let searchUrl: String?
    let whatsappCapable: Bool
    let whatsappStatus: String
    let whatsappE164: String?
    let whatsappSendUrl: String?
    let whatsappReason: String?

    enum CodingKeys: String, CodingKey {
        case script
        case leadId = "lead_id"
        case businessName = "business_name"
        case searchUrl = "search_url"
        case whatsappCapable = "whatsapp_capable"
        case whatsappStatus = "whatsapp_status"
        case whatsappE164 = "whatsapp_e164"
        case whatsappSendUrl = "whatsapp_send_url"
        case whatsappReason = "whatsapp_reason"
    }
}

struct WhatsAppVerifyResponse: Codable {
    let leadId: Int
    let whatsappStatus: String
    let whatsappCapable: Bool
    let whatsappUrl: String?
    let whatsappReason: String?
    let probeStatus: String?

    enum CodingKeys: String, CodingKey {
        case leadId = "lead_id"
        case whatsappStatus = "whatsapp_status"
        case whatsappCapable = "whatsapp_capable"
        case whatsappUrl = "whatsapp_url"
        case whatsappReason = "whatsapp_reason"
        case probeStatus = "probe_status"
    }
}

struct ResearchWebsiteResponse: Codable {
    let leadId: Int
    let websiteStatus: String?
    let existenceStatus: String?
    let availabilityStatus: String?
    let opportunityType: String?
    let identityStatus: String?
    let qualificationLabel: String?

    enum CodingKeys: String, CodingKey {
        case leadId = "lead_id"
        case websiteStatus = "website_status"
        case existenceStatus = "existence_status"
        case availabilityStatus = "availability_status"
        case opportunityType = "opportunity_type"
        case identityStatus = "identity_status"
        case qualificationLabel = "qualification_label"
    }
}

// MARK: - Drafts / Approval Queue

struct DraftSequenceItem: Codable, Identifiable {
    let sequenceId: Int
    let leadId: Int
    let businessName: String
    let nicheKey: String?
    let city: String
    let countryCode: String?
    let timezone: String?
    let websiteUrl: String?
    let recipientEmail: String?
    let state: String
    let deliveryStatus: String?
    let bounceError: String?
    let detectedLanguage: String?
    let currentStep: Int?
    let needScore: Int?
    let qualificationLabel: String?
    let situationLabel: String?
    let emailOpens: Int?
    let hotOpener: Bool?
    let auditReasons: [String]?
    let messages: [DraftMessageItem]

    var id: Int { sequenceId }

    enum CodingKeys: String, CodingKey {
        case city, state, messages, timezone
        case sequenceId = "id"
        case leadId = "lead_id"
        case businessName = "business_name"
        case nicheKey = "niche_key"
        case countryCode = "country_code"
        case websiteUrl = "website_url"
        case recipientEmail = "recipient_email"
        case deliveryStatus = "delivery_status"
        case bounceError = "bounce_error"
        case detectedLanguage = "detected_language"
        case currentStep = "current_step"
        case needScore = "need_score"
        case qualificationLabel = "qualification_label"
        case situationLabel = "situation_label"
        case emailOpens = "email_opens"
        case hotOpener = "hot_opener"
        case auditReasons = "audit_reasons"
    }
}

struct DraftMessageItem: Codable, Identifiable {
    let id: Int
    let step: Int
    let subject: String
    let body: String
    let status: String
    let errorMessage: String?
    let qualityScore: Int?
    let sentAt: String?
    let scheduledFor: String?

    enum CodingKeys: String, CodingKey {
        case id, step, subject, body, status
        case errorMessage = "error_message"
        case qualityScore = "quality_score"
        case sentAt = "sent_at"
        case scheduledFor = "scheduled_for"
    }
}

// MARK: - Multichannel Scripts, Portfolio Match & Language Helpers

struct PortfolioProjectRef: Codable {
    let key: String
    let name: String
    let url: String
    let shortDescription: String

    enum CodingKeys: String, CodingKey {
        case key, name, url
        case shortDescription = "short_description"
    }
}

struct MultichannelScriptsResponse: Codable {
    let leadId: Int
    let businessName: String
    let detectedLanguage: String?
    let languageCode: String
    let languageName: String
    let confidenceScore: Int?
    let detectionReason: String?
    let salesAngle: String
    let outreachAngle: String?
    let angleReason: String?
    let recommendedService: String?
    let skipRecommended: Bool?
    let qualityScore: Int?
    let matchedPortfolio: PortfolioProjectRef?
    let matchedPortfolioNote: String?
    let emailSubject: String
    let emailBody: String
    let instagramDm: String
    let facebookMessage: String
    let whatsappMessage: String
    let whatsappCapable: Bool
    let whatsappStatus: String
    let whatsappSendUrl: String?

    enum CodingKeys: String, CodingKey {
        case leadId = "lead_id"
        case businessName = "business_name"
        case detectedLanguage = "detected_language"
        case languageCode = "language_code"
        case languageName = "language_name"
        case confidenceScore = "confidence_score"
        case detectionReason = "detection_reason"
        case salesAngle = "sales_angle"
        case outreachAngle = "outreach_angle"
        case angleReason = "angle_reason"
        case recommendedService = "recommended_service"
        case skipRecommended = "skip_recommended"
        case qualityScore = "quality_score"
        case matchedPortfolio = "matched_portfolio"
        case matchedPortfolioNote = "matched_portfolio_note"
        case emailSubject = "email_subject"
        case emailBody = "email_body"
        case instagramDm = "instagram_dm"
        case facebookMessage = "facebook_message"
        case whatsappMessage = "whatsapp_message"
        case whatsappCapable = "whatsapp_capable"
        case whatsappStatus = "whatsapp_status"
        case whatsappSendUrl = "whatsapp_send_url"
    }
}

struct LeadLanguageResponse: Codable {
    let leadId: Int
    let languageCode: String
    let languageName: String
    let regenerated: Bool

    enum CodingKeys: String, CodingKey {
        case leadId = "lead_id"
        case languageCode = "language_code"
        case languageName = "language_name"
        case regenerated
    }
}

struct IntelligenceConfirmedFacts: Codable {
    let businessName: String?
    let location: String?
    let whatTheyDo: String?
    let targetCustomers: String?
    let digitalPresenceSummary: String?
    let websiteStatus: String?
    let bookingAndContactSystems: [String]?
    let verifiedStrengths: [String]?
    let verifiedWeaknesses: [String]?
    let uncertaintiesAndMissing: [String]?

    enum CodingKeys: String, CodingKey {
        case location
        case businessName = "business_name"
        case whatTheyDo = "what_they_do"
        case targetCustomers = "target_customers"
        case digitalPresenceSummary = "digital_presence_summary"
        case websiteStatus = "website_status"
        case bookingAndContactSystems = "booking_and_contact_systems"
        case verifiedStrengths = "verified_strengths"
        case verifiedWeaknesses = "verified_weaknesses"
        case uncertaintiesAndMissing = "uncertainties_and_missing"
    }
}

struct IntelligenceRecommendations: Codable {
    let recommendedService: String?
    let whyRelevant: String?
    let outreachAngle: String?
    let skipRecommended: Bool?
    let skipReason: String?

    enum CodingKeys: String, CodingKey {
        case recommendedService = "recommended_service"
        case whyRelevant = "why_relevant"
        case outreachAngle = "outreach_angle"
        case skipRecommended = "skip_recommended"
        case skipReason = "skip_reason"
    }
}

struct IntelligenceCardResponse: Codable {
    let leadId: Int?
    let cacheHit: Bool?
    let sourceMode: String?
    let confidenceScore: Int?
    let stale: Bool?
    let confirmedFacts: IntelligenceConfirmedFacts?
    let aiRecommendations: IntelligenceRecommendations?

    enum CodingKeys: String, CodingKey {
        case stale
        case leadId = "lead_id"
        case cacheHit = "cache_hit"
        case sourceMode = "source_mode"
        case confidenceScore = "confidence_score"
        case confirmedFacts = "confirmed_facts"
        case aiRecommendations = "ai_recommendations"
    }
}

enum LocalTimeHelper {
    static let supportedLanguages: [(code: String, label: String)] = [
        ("en", "EN"), ("fr", "FR"), ("de", "DE"),
        ("es", "ES"), ("nl", "NL"), ("ar", "AR"),
        ("it", "IT"), ("pt", "PT")
    ]

    static func badge(for timezoneId: String?) -> (text: String, isOpen: Bool)? {
        guard let tzId = timezoneId, !tzId.isEmpty, let tz = TimeZone(identifier: tzId) else {
            return nil
        }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        let now = Date()
        let hour = cal.component(.hour, from: now)
        let weekday = cal.component(.weekday, from: now)
        let isBusinessHour = (weekday >= 2 && weekday <= 6) && (hour >= 9 && hour < 17)
        let df = DateFormatter()
        df.timeZone = tz
        df.dateFormat = "h:mm a"
        let clock = df.string(from: now)
        return (isBusinessHour ? "Open now · \(clock)" : "Closed · \(clock)", isBusinessHour)
    }
}

// MARK: - Inbox & Replies

struct InboxMessageItem: Codable, Identifiable {
    let id: Int
    let leadId: Int
    let businessName: String?
    let city: String?
    let leadStatus: String?
    let fromEmail: String?
    let subject: String
    let body: String
    let status: String
    let sentiment: String?
    let sentAt: String?
    let receivedAt: String?
    let replySuggestion: ReplySuggestion?

    enum CodingKeys: String, CodingKey {
        case id, city, subject, body, status, sentiment
        case leadId = "lead_id"
        case businessName = "business_name"
        case leadStatus = "lead_status"
        case fromEmail = "from_email"
        case sentAt = "sent_at"
        case receivedAt = "received_at"
        case replySuggestion = "reply_suggestion"
    }
}

struct InboxClassificationResponse: Codable {
    let messageId: Int
    let sentiment: String
    let changed: Bool
    let leadStatus: String?

    enum CodingKeys: String, CodingKey {
        case sentiment, changed
        case messageId = "message_id"
        case leadStatus = "lead_status"
    }
}

struct ReplySuggestion: Codable {
    let label: String
    let subject: String
    let body: String
}

// MARK: - Suppression

struct SuppressionItem: Codable, Identifiable {
    let id: Int
    let value: String
    let entryType: String
    let reason: String?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, value, reason
        case entryType = "entry_type"
        case createdAt = "created_at"
    }
}

struct SearchProviderStatusResponse: Codable {
    let provider: String
    let hasBraveKey: Bool
    let hasYepKey: Bool
    let braveApiKey: String?
    let yepApiKey: String?
    let ddgsAvailable: Bool
    let quotaExhausted: Bool

    enum CodingKeys: String, CodingKey {
        case provider
        case hasBraveKey = "has_brave_key"
        case hasYepKey = "has_yep_key"
        case braveApiKey = "brave_api_key"
        case yepApiKey = "yep_api_key"
        case ddgsAvailable = "ddgs_available"
        case quotaExhausted = "quota_exhausted"
    }
}

struct SearchEngineSingleCheck: Codable {
    let ok: Bool
    let count: Int
    let status: String
    let error: String?
}

struct SearchProviderTestResponse: Codable {
    let ok: Bool
    let activeProvider: String
    let engines: [String: SearchEngineSingleCheck]

    enum CodingKeys: String, CodingKey {
        case ok, engines
        case activeProvider = "active_provider"
    }
}

// MARK: - Navigation Filter Bridge

struct TelemetryRoute: Equatable {
    let key: String
    let title: String
}

// MARK: - Growth Weapons: Live Buyer Radar & Zero-Cap Daily Mission

struct DailyMissionResponse: Codable {
    let radarOpportunities: [RadarOpportunityItem]
    let whatsappReady: [MissionWhatsAppItem]
    let socialAndForm: [MissionSocialItem]
    let followupEscalations: [MissionSocialItem]

    enum CodingKeys: String, CodingKey {
        case radarOpportunities = "radar_opportunities"
        case whatsappReady = "whatsapp_ready"
        case socialAndForm = "social_and_form"
        case followupEscalations = "followup_escalations"
    }
}

struct RadarOpportunityItem: Codable, Identifiable {
    let id: String
    let title: String
    let url: String
    let source: String
    let snippet: String
    let budgetHint: String?
    let matchedProjectName: String
    let matchedProjectUrl: String
    let suggestedPitch: String
    let discoveredAt: String
    let category: String?
    let signalType: String?
    let countryCode: String?
    let preferredChannel: String?
    let founderName: String?
    let contactEmail: String?
    let status: String

    enum CodingKeys: String, CodingKey {
        case id, title, url, source, snippet, category, status
        case budgetHint = "budget_hint"
        case matchedProjectName = "matched_project_name"
        case matchedProjectUrl = "matched_project_url"
        case suggestedPitch = "suggested_pitch"
        case discoveredAt = "discovered_at"
        case signalType = "signal_type"
        case countryCode = "country_code"
        case preferredChannel = "preferred_channel"
        case founderName = "founder_name"
        case contactEmail = "contact_email"
    }
}

struct InstantHuntResponse: Codable {
    let ok: Bool
    let campaignId: Int?
    let campaignName: String
    let huntedAt: String?
    let leadsFound: Int
    let hotOrUrgent: Int
    let whatsappVerified: Int
    let draftsCreated: Int
    let radarNew: Int
    let radarTotal: Int
    let recentLeads: [LeadItem]?

    enum CodingKeys: String, CodingKey {
        case ok
        case campaignId = "campaign_id"
        case campaignName = "campaign_name"
        case huntedAt = "hunted_at"
        case leadsFound = "leads_found"
        case hotOrUrgent = "hot_or_urgent"
        case whatsappVerified = "whatsapp_verified"
        case draftsCreated = "drafts_created"
        case radarNew = "radar_new"
        case radarTotal = "radar_total"
        case recentLeads = "recent_leads"
    }
}

struct QuickSendEmailResponse: Codable {
    let ok: Bool
    let queued: Bool?
    let sentTo: String
    let dryRun: Bool?
    let sentAt: String?
    let statusNote: String?

    enum CodingKeys: String, CodingKey {
        case ok, queued
        case sentTo = "sent_to"
        case dryRun = "dry_run"
        case sentAt = "sent_at"
        case statusNote = "status_note"
    }
}

struct QuickEmailDraft: Identifiable {
    let id = UUID()
    let leadId: Int?
    let businessName: String
    let initialTo: String
    let initialSubject: String
    let initialBody: String
}

struct MissionWhatsAppItem: Codable, Identifiable {
    let leadId: Int
    let businessName: String
    let city: String
    let countryCode: String?
    let primaryEmail: String?
    let createdAt: String?
    let needScore: Int?
    let whatsappStatus: String?
    let whatsappSendUrl: String?
    let auditUrl: String
    let auditViews: Int?
    let message: String

    var id: Int { leadId }

    enum CodingKeys: String, CodingKey {
        case city, message
        case leadId = "lead_id"
        case businessName = "business_name"
        case countryCode = "country_code"
        case primaryEmail = "primary_email"
        case createdAt = "created_at"
        case needScore = "need_score"
        case whatsappStatus = "whatsapp_status"
        case whatsappSendUrl = "whatsapp_send_url"
        case auditUrl = "audit_url"
        case auditViews = "audit_views"
    }
}

struct MissionSocialItem: Codable, Identifiable {
    let leadId: Int
    let businessName: String
    let city: String
    let primaryEmail: String?
    let createdAt: String?
    let channel: String
    let actionUrl: String?
    let auditUrl: String
    let auditViews: Int?
    let message: String

    var id: Int { leadId }

    enum CodingKeys: String, CodingKey {
        case city, channel, message
        case leadId = "lead_id"
        case businessName = "business_name"
        case primaryEmail = "primary_email"
        case createdAt = "created_at"
        case actionUrl = "action_url"
        case auditUrl = "audit_url"
        case auditViews = "audit_views"
    }
}

// MARK: - Human-Readable Day & Time Formatter for Fetched Clients

enum FetchedDateFormatter {
    private static let isoFrac: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoPlain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private static let timeOnly: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "h:mm a"
        return f
    }()

    private static let dayTime: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "EEE, MMM d · h:mm a"
        return f
    }()

    static func parse(_ raw: String?) -> Date? {
        guard let raw, !raw.isEmpty else { return nil }
        if let d = isoFrac.date(from: raw) { return d }
        if let d = isoPlain.date(from: raw) { return d }
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        f.timeZone = TimeZone(secondsFromGMT: 0)
        return f.date(from: String(raw.prefix(19)))
    }

    static func label(for raw: String?) -> String {
        guard let d = parse(raw) else { return "Recently fetched" }
        let cal = Calendar.current
        if cal.isDateInToday(d) {
            return "Today · \(timeOnly.string(from: d))"
        }
        if cal.isDateInYesterday(d) {
            return "Yesterday · \(timeOnly.string(from: d))"
        }
        return dayTime.string(from: d)
    }

    static func isToday(_ raw: String?) -> Bool {
        guard let d = parse(raw) else { return false }
        return Calendar.current.isDateInToday(d)
    }
}

// MARK: - Campaigns, Presets & Live Background Generation Jobs

struct CampaignItem: Codable, Identifiable, Equatable {
    let id: Int
    let name: String
    let countryCode: String
    let city: String
    let cityPresetKey: String?
    let timezone: String
    let nicheKey: String
    let sources: [String]?
    let dailyCap: Int
    let reviewMode: Bool
    let status: String
    let leadCount: Int
    let protectedCount: Int?
    let unapprovedCount: Int?
    let draftCount: Int?
    let approvedActiveCount: Int?
    let lastScanAt: String?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, name, city, timezone, sources, status
        case countryCode = "country_code"
        case cityPresetKey = "city_preset_key"
        case nicheKey = "niche_key"
        case dailyCap = "daily_cap"
        case reviewMode = "review_mode"
        case leadCount = "lead_count"
        case protectedCount = "protected_count"
        case unapprovedCount = "unapproved_count"
        case draftCount = "draft_count"
        case approvedActiveCount = "approved_active_count"
        case lastScanAt = "last_scan_at"
        case createdAt = "created_at"
    }
}

struct StreamPresetItem: Codable, Identifiable, Hashable {
    let key: String
    let nicheKey: String
    let label: String
    let subtitle: String
    let bestChannel: String

    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, label, subtitle
        case nicheKey = "niche_key"
        case bestChannel = "best_channel"
    }
}

struct PresetsResponse: Codable {
    let cities: [CityPresetItem]
    let niches: [NichePresetItem]
    let streamPresets: [StreamPresetItem]?

    enum CodingKeys: String, CodingKey {
        case cities, niches
        case streamPresets = "stream_presets"
    }
}

struct MailboxItem: Codable, Identifiable {
    let email: String
    let label: String
    let isPrimary: Bool
    let enabled: Bool
    let dailyCap: Int
    let effectiveCap: Int
    let warmingUp: Bool
    let sentToday: Int
    let remaining: Int
    let sent7d: Int
    let bounced7d: Int
    let bounceRate7d: Double
    let status: String
    let statusNote: String?

    var id: String { email }

    enum CodingKeys: String, CodingKey {
        case email, label, enabled, remaining, status
        case isPrimary = "is_primary"
        case dailyCap = "daily_cap"
        case effectiveCap = "effective_cap"
        case warmingUp = "warming_up"
        case sentToday = "sent_today"
        case sent7d = "sent_7d"
        case bounced7d = "bounced_7d"
        case bounceRate7d = "bounce_rate_7d"
        case statusNote = "status_note"
    }
}

struct MailboxesResponse: Codable {
    let mailboxes: [MailboxItem]
    let totalDailyCap: Int
    let sentToday: Int
    let maxExtra: Int

    enum CodingKeys: String, CodingKey {
        case mailboxes
        case totalDailyCap = "total_daily_cap"
        case sentToday = "sent_today"
        case maxExtra = "max_extra"
    }
}

struct MailboxToggleResponse: Codable {
    let ok: Bool
    let mailboxes: [MailboxItem]
}

struct MailboxConnectionResult: Codable {
    let ok: Bool?
    let smtpOk: Bool?
    let imapOk: Bool?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case ok, error
        case smtpOk = "smtp_ok"
        case imapOk = "imap_ok"
    }
}

struct MailboxSaveResponse: Codable {
    let saved: Bool
    let email: String
    let connection: MailboxConnectionResult?
    let mailboxes: [MailboxItem]
    let totalDailyCap: Int

    enum CodingKeys: String, CodingKey {
        case saved, email, connection, mailboxes
        case totalDailyCap = "total_daily_cap"
    }
}

struct CityPresetItem: Codable, Identifiable, Hashable {
    let key: String
    let city: String
    let region: String
    let countryCode: String
    let countryName: String
    let timezone: String

    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, city, region, timezone
        case countryCode = "country_code"
        case countryName = "country_name"
    }
}

struct NichePresetItem: Codable, Identifiable, Hashable {
    let key: String
    let label: String
    let typicalValueHint: String?

    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, label
        case typicalValueHint = "typical_value_hint"
    }
}

struct JobLaunchResponse: Codable {
    let jobId: String
    let status: String

    enum CodingKeys: String, CodingKey {
        case status
        case jobId = "job_id"
    }
}

struct JobStatusResponse: Codable, Identifiable {
    let id: String
    let kind: String?
    let title: String?
    let campaignId: Int?
    let status: String
    let percent: Int
    let stageIndex: Int?
    let stageLabel: String?
    let detail: String?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case id, kind, title, status, percent, detail, error
        case campaignId = "campaign_id"
        case stageIndex = "stage_index"
        case stageLabel = "stage_label"
    }

    var isFinished: Bool {
        let low = status.lowercased()
        return low == "completed" || low == "done" || low == "failed" || low == "error"
    }

    var isSuccess: Bool {
        let low = status.lowercased()
        return low == "completed" || low == "done"
    }
}

// MARK: - Phase 7: Reachable-First Opportunity Queue

struct OpportunityContactMethod: Codable, Equatable {
    let type: String
    let value: String
    let verified: Bool
    let status: String?
    let source: String?
}

struct OpportunityItem: Codable, Identifiable {
    let id: Int
    let campaignId: Int?
    let businessName: String
    let nicheKey: String
    let city: String
    let countryCode: String
    let timezone: String?
    let phone: String?
    let websiteUrl: String?
    let rootDomain: String?
    let socialUrl: String?
    let primaryEmail: String?
    let primaryEmailVerified: Bool?
    let primaryEmailStatus: String?
    let primaryEmailLabel: String?
    let whatsappCapable: Bool?
    let whatsappVerified: Bool?
    let whatsappStatus: String?
    let whatsappE164: String?
    let whatsappUrl: String?
    let status: String
    let qualificationLabel: String
    let needBucket: String?
    let overallScore: Int
    let clientFitScore: Int?
    let clientFitReasons: [String]?
    let clientFitScoreFactors: [String: Int]?
    let sourceReference: String?
    let websiteEvidenceUrl: String?
    let contactEvidenceUrl: String?
    let identityStatus: String?
    let identityConfidence: Double?
    let opportunityType: String?
    let websiteStatus: String?
    let recommendedService: String
    let evidenceSummary: String
    let outreachAngle: String?
    let contactMethods: [OpportunityContactMethod]?
    let hasVerifiedContact: Bool
    let detectedLanguage: String?
    let googleRating: Double?
    let googleReviewCount: Int?
    let hasCachedDossier: Bool?
    let positiveFactors: [String]?
    let missingInformation: [String]?
    let source: String?
    let sourceCategory: String?
    let sourceLabel: String?
    let preferredChannel: String?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, city, phone, status, timezone
        case campaignId = "campaign_id"
        case businessName = "business_name"
        case nicheKey = "niche_key"
        case countryCode = "country_code"
        case websiteUrl = "website_url"
        case rootDomain = "root_domain"
        case socialUrl = "social_url"
        case primaryEmail = "primary_email"
        case primaryEmailVerified = "primary_email_verified"
        case primaryEmailStatus = "primary_email_status"
        case primaryEmailLabel = "primary_email_label"
        case whatsappCapable = "whatsapp_capable"
        case whatsappVerified = "whatsapp_verified"
        case whatsappStatus = "whatsapp_status"
        case whatsappE164 = "whatsapp_e164"
        case whatsappUrl = "whatsapp_url"
        case qualificationLabel = "qualification_label"
        case needBucket = "need_bucket"
        case overallScore = "overall_score"
        case clientFitScore = "client_fit_score"
        case clientFitReasons = "client_fit_reasons"
        case clientFitScoreFactors = "client_fit_score_factors"
        case sourceReference = "source_reference"
        case websiteEvidenceUrl = "website_evidence_url"
        case contactEvidenceUrl = "contact_evidence_url"
        case identityStatus = "identity_status"
        case identityConfidence = "identity_confidence"
        case opportunityType = "opportunity_type"
        case websiteStatus = "website_status"
        case recommendedService = "recommended_service"
        case evidenceSummary = "evidence_summary"
        case outreachAngle = "outreach_angle"
        case contactMethods = "contact_methods"
        case hasVerifiedContact = "has_verified_contact"
        case detectedLanguage = "detected_language"
        case googleRating = "google_rating"
        case googleReviewCount = "google_review_count"
        case hasCachedDossier = "has_cached_dossier"
        case positiveFactors = "positive_factors"
        case missingInformation = "missing_information"
        case source
        case sourceCategory = "source_category"
        case sourceLabel = "source_label"
        case preferredChannel = "preferred_channel"
        case createdAt = "created_at"
    }

    func asLeadItem() -> LeadItem {
        LeadItem(
            id: id,
            campaignId: campaignId,
            businessName: businessName,
            nicheKey: nicheKey,
            city: city,
            countryCode: countryCode,
            timezone: timezone,
            phone: phone,
            websiteUrl: websiteUrl,
            rootDomain: rootDomain,
            socialUrl: socialUrl,
            primaryEmail: primaryEmail,
            status: status,
            needScore: overallScore,
            needBucket: needBucket ?? qualificationLabel.lowercased(),
            identityStatus: identityStatus,
            identityConfidence: identityConfidence,
            qualificationLabel: qualificationLabel,
            websiteStatus: websiteStatus,
            existenceStatus: nil,
            availabilityStatus: nil,
            opportunityType: opportunityType,
            detectedLanguage: detectedLanguage,
            whatsappCapable: whatsappCapable,
            whatsappStatus: whatsappStatus,
            whatsappE164: whatsappE164,
            whatsappUrl: whatsappUrl,
            googleRating: googleRating,
            googleReviewCount: googleReviewCount,
            verificationStatus: primaryEmailStatus,
            verificationLabel: primaryEmailLabel,
            identityEvidence: positiveFactors,
            identityConflicts: missingInformation,
            servicesFound: nil,
            source: source,
            sourceCategory: sourceCategory,
            sourceLabel: sourceLabel,
            preferredChannel: preferredChannel,
            createdAt: createdAt
        )
    }
}

struct OpportunityQueueResponse: Codable {
    let bucket: String
    let sourceCategory: String?
    let total: Int
    let limit: Int
    let offset: Int
    let hasMore: Bool
    let bucketCounts: [String: Int]
    let sourceCounts: [String: Int]?
    let items: [OpportunityItem]

    enum CodingKeys: String, CodingKey {
        case bucket, total, limit, offset, items
        case sourceCategory = "source_category"
        case hasMore = "has_more"
        case bucketCounts = "bucket_counts"
        case sourceCounts = "source_counts"
    }
}

// MARK: - Phase 8: Unified Follow-Up Tracking & WhatsApp Sent Confirmation

struct FollowupSuggestedDate: Codable, Equatable {
    let dueAt: String
    let dueLocalLabel: String
    let timezone: String

    enum CodingKeys: String, CodingKey {
        case timezone
        case dueAt = "due_at"
        case dueLocalLabel = "due_local_label"
    }
}

struct FollowupItem: Codable, Identifiable {
    let id: String
    let leadId: Int
    let businessName: String
    let city: String
    let countryCode: String
    let leadTimezone: String
    let channel: String
    let note: String
    let dueAt: String?
    let dueLocalLabel: String
    let status: String
    let bucket: String
    let isOverdue: Bool
    let isDueToday: Bool

    enum CodingKeys: String, CodingKey {
        case id, city, channel, note, status, bucket
        case leadId = "lead_id"
        case businessName = "business_name"
        case countryCode = "country_code"
        case leadTimezone = "lead_timezone"
        case dueAt = "due_at"
        case dueLocalLabel = "due_local_label"
        case isOverdue = "is_overdue"
        case isDueToday = "is_due_today"
    }
}

struct FollowupListResponse: Codable {
    let scope: String
    let total: Int
    let limit: Int
    let offset: Int
    let hasMore: Bool
    let counts: [String: Int]
    let items: [FollowupItem]

    enum CodingKeys: String, CodingKey {
        case scope, total, limit, offset, counts, items
        case hasMore = "has_more"
    }
}

struct FollowupSingleResponse: Codable {
    let created: Bool?
    let duplicatePrevented: Bool?
    let followup: FollowupItem

    enum CodingKeys: String, CodingKey {
        case created, followup
        case duplicatePrevented = "duplicate_prevented"
    }
}

struct ManualSentConfirmResponse: Codable {
    let recorded: Bool
    let duplicatePrevented: Bool
    let messageId: Int
    let channel: String
    let status: String
    let sentAt: String
    let leadStatus: String
    let suggestedFollowup: FollowupSuggestedDate
    let followup: FollowupItem?

    enum CodingKeys: String, CodingKey {
        case recorded, channel, status, followup
        case duplicatePrevented = "duplicate_prevented"
        case messageId = "message_id"
        case sentAt = "sent_at"
        case leadStatus = "lead_status"
        case suggestedFollowup = "suggested_followup"
    }
}

struct OutreachOutcomeResponse: Codable {
    let leadId: Int
    let previousStage: String
    let canonicalStage: String
    let leadStatus: String
    let allowedNextOutcomes: [String]
    let replyMessageId: Int?
    let lossReason: String?
    let nextActionReminder: FollowupItem?

    enum CodingKeys: String, CodingKey {
        case leadId = "lead_id"
        case previousStage = "previous_stage"
        case canonicalStage = "canonical_stage"
        case leadStatus = "lead_status"
        case allowedNextOutcomes = "allowed_next_outcomes"
        case replyMessageId = "reply_message_id"
        case lossReason = "loss_reason"
        case nextActionReminder = "next_action_reminder"
    }
}

struct TimelineEventItem: Codable, Identifiable {
    let id: String
    let kind: String
    let messageId: Int?
    let followupId: String?
    let direction: String
    let channel: String
    let status: String
    let rawStatus: String?
    let confirmationSource: String?
    let deliveryConfirmed: Bool?
    let title: String
    let body: String
    let errorMessage: String?
    let timestamp: String

    enum CodingKeys: String, CodingKey {
        case id, kind, direction, channel, status, title, body, timestamp
        case messageId = "message_id"
        case followupId = "followup_id"
        case rawStatus = "raw_status"
        case confirmationSource = "confirmation_source"
        case deliveryConfirmed = "delivery_confirmed"
        case errorMessage = "error_message"
    }
}

struct LeadTimelineResponse: Codable {
    let leadId: Int
    let businessName: String
    let timezone: String
    let canonicalStage: String
    let leadStatus: String
    let lossReason: String?
    let outreachOutcomeNote: String?
    let allowedNextOutcomes: [String]
    let suggestedFollowup: FollowupSuggestedDate
    let openFollowupsCount: Int
    let followups: [FollowupItem]
    let countsByChannel: [String: Int]
    let total: Int
    let hasMore: Bool
    let items: [TimelineEventItem]

    enum CodingKeys: String, CodingKey {
        case timezone, followups, total, items
        case leadId = "lead_id"
        case businessName = "business_name"
        case canonicalStage = "canonical_stage"
        case leadStatus = "lead_status"
        case lossReason = "loss_reason"
        case outreachOutcomeNote = "outreach_outcome_note"
        case allowedNextOutcomes = "allowed_next_outcomes"
        case suggestedFollowup = "suggested_followup"
        case openFollowupsCount = "open_followups_count"
        case countsByChannel = "counts_by_channel"
        case hasMore = "has_more"
    }
}
