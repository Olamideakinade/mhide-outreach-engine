import SwiftUI
import UIKit

struct LeadsView: View {
    @EnvironmentObject var api: APIClient
    @Binding var telemetryRoute: TelemetryRoute?

    @State private var leads: [LeadItem] = []
    @State private var opportunitiesById: [Int: OpportunityItem] = [:]
    @State private var bucketCounts: [String: Int] = [:]
    @State private var sourceCounts: [String: Int] = [:]
    @State private var totalCount: Int = 0
    @State private var hasMore: Bool = false
    @State private var isLoadingMore: Bool = false
    @State private var loadError: String?
    @State private var searchText = ""
    @State private var activeFilter: String = "priority"
    @State private var activeSourceCategory: String = "all"
    @State private var isLoading = true
    @State private var selectMode = false
    @State private var checkedIds: Set<Int> = []
    @State private var selectedLead: LeadItem?
    @State private var showCampaigns = false
    @State private var toast: String?
    @Namespace private var filterNS
    @Namespace private var sourceNS

    private let pageSize = 25

    private let filters: [(String, String)] = [
        ("client_fit", "Client Fit"),
        ("priority", "All"),
        ("whatsapp", "WhatsApp"),
        ("hot", "HOT"),
        ("warm", "WARM"),
        ("review", "Review"),
        ("unreachable", "No Contact"),
        ("sent", "Sent"),
    ]

    private let sourceCategories: [(String, String, String)] = [
        ("all", "All Sources", "square.grid.2x2"),
        ("campaign", "Campaigns", "globe"),
        ("new_company", "New Co", "building.2.fill"),
        ("web3_builder", "Web3", "link.circle.fill"),
        ("linktree_brand", "Bio / Ads", "sparkles"),
        ("indie_mvp", "Startups", "paperplane.fill"),
    ]

    private func sourcePillCount(for key: String) -> Int? {
        guard !sourceCounts.isEmpty else { return nil }
        return sourceCounts[key]
    }

    private func channelBadgeStyle(for lead: LeadItem, opp: OpportunityItem?) -> (label: String, color: Color) {
        let cat = (opp?.sourceCategory ?? lead.sourceCategory ?? "campaign").lowercased()
        switch cat {
        case "new_company":
            return ("NEW CO", ProspectraPalette.emerald)
        case "web3_builder":
            return ("WEB3", Color(red: 0.45, green: 0.72, blue: 1.0))
        case "linktree_brand":
            return ("BIO / ADS", ProspectraPalette.amber)
        case "indie_mvp":
            return ("STARTUP", Color(red: 0.80, green: 0.62, blue: 1.0))
        default:
            return ("CAMPAIGN", ProspectraPalette.textSecondary)
        }
    }

    private func pillCount(for key: String) -> Int? {
        guard !bucketCounts.isEmpty else { return nil }
        switch key {
        case "client_fit": return bucketCounts["CLIENT_FIT"]
        case "priority": return bucketCounts["PRIORITY"]
        case "hot": return bucketCounts["HOT"]
        case "warm": return bucketCounts["WARM"]
        case "review": return bucketCounts["NEEDS_REVIEW"]
        case "unreachable": return bucketCounts["UNREACHABLE"]
        case "whatsapp": return bucketCounts["WHATSAPP_VERIFIED"]
        case "sent": return bucketCounts["SENT"]
        default: return nil
        }
    }

    private func queueQueryParams(for filter: String) -> (bucket: String, whatsappOnly: Bool) {
        switch filter {
        case "client_fit": return ("CLIENT_FIT", false)
        case "hot": return ("HOT", false)
        case "warm": return ("WARM", false)
        case "review": return ("NEEDS_REVIEW", false)
        case "unreachable": return ("UNREACHABLE", false)
        case "whatsapp": return ("ALL", true)
        case "sent": return ("SENT", false)
        default: return ("priority", false)
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Header
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(telemetryRoute?.title ?? (activeFilter == "client_fit" ? "Client Fit" : (activeFilter == "whatsapp" ? "WhatsApp Leads" : (activeFilter == "sent" ? "Sent Leads" : "Leads"))))
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(
                                selectMode
                                    ? "\(checkedIds.count) lead(s) checked"
                                    : (telemetryRoute == nil && activeFilter == "client_fit"
                                        ? "\(leads.count) verified, evidence-backed client-fit lead(s)"
                                        : (telemetryRoute == nil && activeFilter == "whatsapp"
                                        ? "\(leads.count) verified WhatsApp lead(s)"
                                        : (telemetryRoute == nil && activeFilter == "sent"
                                            ? "\(leads.count) contacted lead(s)"
                                            : (telemetryRoute == nil && totalCount > 0
                                                ? "\(leads.count) of \(totalCount) ranked opportunities"
                                                : "\(leads.count) businesses indexed"))))
                            )
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(selectMode ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                            .contentTransition(.numericText())
                            .animation(.spring(response: 0.35, dampingFraction: 0.8), value: leads.count)
                            .animation(.spring(response: 0.35, dampingFraction: 0.8), value: checkedIds.count)
                        }
                        Spacer()

                        if telemetryRoute != nil {
                            Button {
                                Haptics.tap()
                                telemetryRoute = nil
                                Task { await loadLeads() }
                            } label: {
                                Label("Clear", systemImage: "xmark.circle.fill")
                                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, 6)
                                    .background(Capsule().fill(Color.white.opacity(0.14)))
                            }
                            .buttonStyle(.plain)
                        }

                        Button {
                            Haptics.impact()
                            showCampaigns = true
                        } label: {
                            Image(systemName: "plus.circle.fill")
                                .font(.system(size: 16, weight: .semibold))
                                .foregroundStyle(.white)
                                .frame(width: 32, height: 32)
                                .liquidGlassCapsule(interactive: true)
                        }
                        .buttonStyle(TactileButtonStyle())

                        if !leads.isEmpty {
                            Button {
                                Haptics.tap()
                                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                                    if !selectMode {
                                        selectMode = true
                                    } else if checkedIds.count < leads.count {
                                        checkedIds = Set(leads.map(\.id))
                                    } else {
                                        checkedIds.removeAll()
                                        selectMode = false
                                    }
                                }
                            } label: {
                                Text(!selectMode ? "Select" : (checkedIds.count < leads.count ? "All" : "Done"))
                                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                                    .foregroundStyle(selectMode ? Color.black : .white)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 7)
                                    .background(Capsule().fill(selectMode ? ProspectraPalette.emerald : ProspectraPalette.surfaceHigh))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                    }
                    .padding(.horizontal, 18)

                    // Sleek Search Bar
                    HStack(spacing: 10) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 14, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                        TextField("Search businesses, cities, domains…", text: $searchText)
                            .font(.system(size: 14, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textPrimary)
                            .onSubmit { Task { await loadLeads() } }
                        if !searchText.isEmpty {
                            Button {
                                searchText = ""
                                Task { await loadLeads() }
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .foregroundStyle(ProspectraPalette.textMuted)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 11)
                    .background(
                        RoundedRectangle(cornerRadius: 16, style: .continuous)
                            .fill(ProspectraPalette.surface)
                            .overlay(
                                RoundedRectangle(cornerRadius: 16, style: .continuous)
                                    .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 1)
                            )
                    )
                    .padding(.horizontal, 18)

                    // Filter Pills + Source Channel Categories
                    if telemetryRoute == nil {
                        VStack(spacing: 8) {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 8) {
                                    ForEach(filters, id: \.0) { key, title in
                                        let active = activeFilter == key
                                        let countVal = pillCount(for: key)
                                        Button {
                                            Haptics.tap()
                                            withAnimation(.spring(response: 0.24, dampingFraction: 0.84)) {
                                                activeFilter = key
                                            }
                                            Task { await loadLeads(reset: true) }
                                        } label: {
                                            HStack(spacing: 5) {
                                                Text(title)
                                                if let countVal {
                                                    Text("\(countVal)")
                                                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                                        .foregroundStyle(active ? Color.black.opacity(0.65) : ProspectraPalette.textMuted)
                                                }
                                            }
                                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                            .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                            .padding(.horizontal, 14)
                                            .padding(.vertical, 7)
                                            .background {
                                                if active {
                                                    Capsule()
                                                        .fill(Color.white)
                                                        .matchedGeometryEffect(id: "lead_filter_pill", in: filterNS)
                                                } else {
                                                    Capsule()
                                                        .fill(ProspectraPalette.surface)
                                                        .overlay(
                                                            Capsule()
                                                                .strokeBorder(Color.white.opacity(0.08), lineWidth: 1)
                                                        )
                                                }
                                            }
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                .padding(.horizontal, 18)
                            }

                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 6) {
                                    ForEach(sourceCategories, id: \.0) { key, title, icon in
                                        let active = activeSourceCategory == key
                                        let cnt = sourcePillCount(for: key)
                                        Button {
                                            Haptics.tick()
                                            withAnimation(.spring(response: 0.24, dampingFraction: 0.84)) {
                                                activeSourceCategory = key
                                            }
                                            Task { await loadLeads(reset: true) }
                                        } label: {
                                            HStack(spacing: 4) {
                                                Image(systemName: icon)
                                                    .font(.system(size: 9.5, weight: .bold))
                                                Text(title)
                                                if let cnt, cnt > 0 {
                                                    Text("\(cnt)")
                                                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                                        .opacity(active ? 0.72 : 0.60)
                                                }
                                            }
                                            .font(.system(size: 11, weight: .semibold, design: .rounded))
                                            .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                            .padding(.horizontal, 11)
                                            .padding(.vertical, 5.5)
                                            .background {
                                                if active {
                                                    Capsule()
                                                        .fill(ProspectraPalette.emerald)
                                                        .matchedGeometryEffect(id: "lead_source_pill", in: sourceNS)
                                                } else {
                                                    Capsule()
                                                        .fill(Color.white.opacity(0.055))
                                                        .overlay(
                                                            Capsule()
                                                                .strokeBorder(Color.white.opacity(0.08), lineWidth: 0.7)
                                                        )
                                                }
                                            }
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                .padding(.horizontal, 18)
                            }
                        }
                    }

                    // Leads List
                    if isLoading && leads.isEmpty {
                        LuxuryPreloaderView()
                        Spacer()
                    } else if let errText = loadError, leads.isEmpty {
                        VStack(spacing: 12) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 28))
                                .foregroundStyle(ProspectraPalette.amber)
                            Text("Couldn't Load Queue")
                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(errText)
                                .font(.system(size: 12.5))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .multilineTextAlignment(.center)
                            Button {
                                Haptics.tap()
                                Task { await loadLeads(reset: true, forceFresh: true) }
                            } label: {
                                Text("Retry")
                                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(Color.black)
                                    .padding(.horizontal, 24)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(Color.white))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .padding(.top, 2)
                        }
                        .frame(maxWidth: .infinity)
                        .designerCard(radius: 24, padding: 28)
                        .padding(.horizontal, 18)
                        Spacer()
                    } else if leads.isEmpty {
                        VStack(spacing: 10) {
                            Image(systemName: "magnifyingglass")
                                .font(.system(size: 28))
                                .foregroundStyle(ProspectraPalette.textMuted)
                            Text("No matching leads")
                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text("Try another filter or pull down to refresh.")
                                .font(.system(size: 13))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        .frame(maxWidth: .infinity)
                        .designerCard(radius: 24, padding: 28)
                        .padding(.horizontal, 18)
                        Spacer()
                    } else {
                        ScrollView(showsIndicators: false) {
                            LazyVStack(spacing: 10) {
                                ForEach(Array(leads.enumerated()), id: \.element.id) { idx, lead in
                                    SwipeActionsRow(
                                        onDelete: { deleteSingle(lead) },
                                        onSuppress: { suppressSingle(lead) }
                                    ) {
                                        Button {
                                            if selectMode {
                                                toggleCheck(lead.id)
                                            } else {
                                                Haptics.tap()
                                                selectedLead = lead
                                            }
                                        } label: {
                                            leadRow(lead)
                                        }
                                        .buttonStyle(TactileButtonStyle(scale: 0.98))
                                    }
                                    .staggerEntrance(index: min(idx, 6))
                                    .creativeScrollMotion()
                                    .onAppear {
                                        if telemetryRoute == nil && hasMore && !isLoadingMore && idx == leads.count - 1 {
                                            Task { await loadMoreOpportunities() }
                                        }
                                    }
                                }

                                if telemetryRoute == nil && (hasMore || isLoadingMore) {
                                    Button {
                                        Haptics.tap()
                                        Task { await loadMoreOpportunities() }
                                    } label: {
                                        HStack(spacing: 8) {
                                            if isLoadingMore {
                                                ProgressView()
                                                    .tint(.white)
                                                    .scaleEffect(0.85)
                                                Text("Loading more…")
                                            } else {
                                                Text("Load More (\(leads.count) of \(totalCount))")
                                            }
                                        }
                                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 12)
                                        .background(
                                            RoundedRectangle(cornerRadius: 16, style: .continuous)
                                                .fill(ProspectraPalette.surface)
                                                .overlay(
                                                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                                                        .strokeBorder(Color.white.opacity(0.08), lineWidth: 1)
                                                )
                                        )
                                    }
                                    .buttonStyle(TactileButtonStyle())
                                    .disabled(isLoadingMore)
                                    .padding(.top, 4)
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, selectMode && !checkedIds.isEmpty ? 156 : 104)
                        }
                        .refreshable {
                            Haptics.tap()
                            await loadLeads(reset: true, forceFresh: true)
                        }
                    }
                }
                .padding(.top, 10)

                if selectMode && !checkedIds.isEmpty {
                    VStack {
                        Spacer()
                        FloatingBulkActionBar(
                            count: checkedIds.count,
                            showApprove: false,
                            onSuppress: { bulkSuppressChecked() },
                            onDelete: { bulkDeleteChecked() },
                            onCancel: {
                                Haptics.tap()
                                withAnimation {
                                    checkedIds.removeAll()
                                    selectMode = false
                                }
                            }
                        )
                        .padding(.bottom, 86)
                    }
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
            .navigationBarHidden(true)
            .overlay(alignment: .top) {
                if let toast {
                    Text(toast)
                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 9)
                        .liquidGlassCapsule(interactive: false)
                        .padding(.top, 8)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .sheet(item: $selectedLead) { lead in
                LeadDetailSheet(
                    lead: lead,
                    onUpdated: { Task { await loadLeads(reset: true, forceFresh: true) } },
                    onContacted: {
                        api.invalidateOpportunityCache()
                        if activeFilter != "sent" && telemetryRoute == nil {
                            withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                                leads.removeAll { $0.id == lead.id }
                                checkedIds.remove(lead.id)
                            }
                            showToast("Moved to Sent tab")
                        }
                        Task { await loadLeads(reset: true, forceFresh: true) }
                    },
                    onSuppress: { suppressSingle(lead) },
                    onDelete: { deleteSingle(lead) }
                )
            }
            .sheet(isPresented: $showCampaigns) {
                CampaignsView(openBuilderOnAppear: false) {
                    api.invalidateOpportunityCache()
                    Task { await loadLeads(reset: true, forceFresh: true) }
                }
            }
        }
        .task { await loadLeads() }
        .onChange(of: telemetryRoute) { _, _ in
            Task { await loadLeads() }
        }
    }

    private func leadRow(_ lead: LeadItem) -> some View {
        let isChecked = checkedIds.contains(lead.id)
        let opp = opportunitiesById[lead.id]
        let waVerified = opp?.whatsappVerified ?? LeadDisplayFormatter.isWhatsAppVerified(lead.whatsappStatus)
        let emailVerified = opp?.primaryEmailVerified == true
        return HStack(spacing: 13) {
            if selectMode {
                AnimatedCheckCircle(checked: isChecked)
            }

            BrandAvatarView(name: lead.businessName, size: 44)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    let chBadge = channelBadgeStyle(for: lead, opp: opp)
                    Text(chBadge.label)
                        .font(.system(size: 9, weight: .bold, design: .rounded))
                        .tracking(0.4)
                        .foregroundStyle(chBadge.color)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(chBadge.color.opacity(0.14)))
                    Text(lead.businessName)
                        .font(.system(size: 15, weight: .semibold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .lineLimit(1)
                    if (lead.qualificationLabel ?? lead.needBucket.uppercased()) == "HOT" {
                        Circle()
                            .fill(ProspectraPalette.emerald)
                            .frame(width: 6, height: 6)
                    }
                    if opp?.hasCachedDossier == true {
                        Image(systemName: "sparkles")
                            .font(.system(size: 9.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.emerald.opacity(0.85))
                    }
                }

                Text("\(lead.city), \(lead.countryCode)  ·  \(lead.nicheKey.replacingOccurrences(of: "_", with: " ").capitalized)")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .lineLimit(1)

                if let opp {
                    if activeFilter == "client_fit" {
                        Text("Fit \(opp.clientFitScore ?? opp.overallScore) · Source: \(opp.sourceLabel ?? opp.source ?? "Unknown")")
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.modernGreenMint.opacity(0.9))
                            .lineLimit(1)
                        if let sourceReference = opp.sourceReference {
                            Text("Source reference: \(sourceReference)")
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                                .lineLimit(1)
                        }
                        Text((opp.clientFitReasons ?? []).joined(separator: " · "))
                            .font(.system(size: 10.5, weight: .regular))
                            .foregroundStyle(ProspectraPalette.textMuted)
                            .lineLimit(2)
                        if let factors = opp.clientFitScoreFactors {
                            Text([
                                ("Opportunity", factors["opportunity_evidence"]),
                                ("Contact", factors["reachability"]),
                                ("Identity", factors["identity_confidence"]),
                                ("Business value", factors["business_value"]),
                                ("Service fit", factors["digital_maturity_fit"]),
                            ]
                            .compactMap { label, score in score.map { "\(label) \($0)" } }
                            .joined(separator: " · "))
                                .font(.system(size: 9.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                                .lineLimit(1)
                        }
                    } else {
                        Text(opp.recommendedService)
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.modernGreenMint.opacity(0.9))
                            .lineLimit(1)
                        Text(opp.evidenceSummary)
                            .font(.system(size: 10.5, weight: .regular))
                            .foregroundStyle(ProspectraPalette.textMuted)
                            .lineLimit(2)
                    }
                }

                HStack(spacing: 8) {
                    if let email = lead.primaryEmail, !email.isEmpty {
                        let eLabel = emailVerified ? "Email ✓" : (opp?.primaryEmailLabel ?? "Email")
                        Label(eLabel, systemImage: "envelope.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(emailVerified ? ProspectraPalette.emerald : ProspectraPalette.amber)
                    }
                    if waVerified {
                        Label("WA Verified", systemImage: "message.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.emerald)
                    } else if lead.whatsappCapable == true {
                        Label("WA Unverified", systemImage: "message.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.amber)
                    } else if let ph = lead.phone, !ph.isEmpty {
                        Label("Phone", systemImage: "phone.fill")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                    }
                    if (lead.opportunityType ?? "").uppercased().contains("MOBILE_APP") {
                        Label("App Pitch", systemImage: "iphone")
                            .font(.system(size: 10.5, weight: .bold))
                            .foregroundStyle(.white)
                    } else if let ws = lead.websiteStatus, !ws.isEmpty {
                        Text(ws.replacingOccurrences(of: "_", with: " ").lowercased())
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textMuted)
                            .lineLimit(1)
                    }
                }

                HStack(spacing: 6) {
                    if let lang = lead.detectedLanguage, !lang.isEmpty {
                        Text(lang.prefix(2).uppercased())
                            .font(.system(size: 9.5, weight: .bold, design: .rounded))
                            .foregroundStyle(.white.opacity(0.9))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Capsule().fill(Color.white.opacity(0.10)))
                    }
                    if let tzBadge = LocalTimeHelper.badge(for: lead.timezone) {
                        HStack(spacing: 3) {
                            Circle()
                                .fill(tzBadge.isOpen ? ProspectraPalette.emerald : ProspectraPalette.textMuted)
                                .frame(width: 5, height: 5)
                            Text(tzBadge.text)
                                .font(.system(size: 10, weight: .semibold))
                        }
                        .foregroundStyle(tzBadge.isOpen ? ProspectraPalette.emerald : ProspectraPalette.textMuted)
                    } else {
                        Image(systemName: "clock")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text(FetchedDateFormatter.label(for: lead.createdAt))
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(FetchedDateFormatter.isToday(lead.createdAt) ? ProspectraPalette.modernGreen : ProspectraPalette.textMuted)
                    }
                }
            }

            Spacer()

            HStack(spacing: 8) {
                if let score = lead.needScore {
                    MiniScoreRing(score: score)
                }
                Image(systemName: "chevron.right")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }
        }
        .designerCard(radius: 20, padding: 14)
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .strokeBorder(isChecked ? ProspectraPalette.emerald.opacity(0.7) : .clear, lineWidth: 1.4)
        )
    }

    private func toggleCheck(_ id: Int) {
        Haptics.tick()
        withAnimation(.spring(response: 0.25, dampingFraction: 0.72)) {
            if checkedIds.contains(id) { checkedIds.remove(id) } else { checkedIds.insert(id) }
        }
    }

    private func deleteSingle(_ lead: LeadItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            leads.removeAll { $0.id == lead.id }
            checkedIds.remove(lead.id)
        }
        Task {
            do {
                try await api.deleteLead(id: lead.id)
                showToast("Deleted \(lead.businessName)")
                _ = try? await api.fetchOverview()
                await loadLeads(reset: true, forceFresh: true)
            } catch {
                Haptics.error()
                showToast("Delete failed: \(error.localizedDescription)")
                await loadLeads(reset: true, forceFresh: true)
            }
        }
    }

    private func suppressSingle(_ lead: LeadItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            leads.removeAll { $0.id == lead.id }
            checkedIds.remove(lead.id)
        }
        Task {
            do {
                try await api.bulkSuppressLeads(leads: [lead])
                showToast("Suppressed \(lead.businessName)")
                _ = try? await api.fetchOverview()
                await loadLeads(reset: true, forceFresh: true)
            } catch {
                Haptics.error()
                showToast("Suppress failed: \(error.localizedDescription)")
                await loadLeads(reset: true, forceFresh: true)
            }
        }
    }

    private func bulkDeleteChecked() {
        let ids = Array(checkedIds)
        guard !ids.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            leads.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        Task {
            do {
                try await api.bulkDeleteLeads(ids: ids)
                showToast("Deleted \(ids.count) lead(s)")
                _ = try? await api.fetchOverview()
                await loadLeads(reset: true, forceFresh: true)
            } catch {
                Haptics.error()
                showToast("Bulk delete failed: \(error.localizedDescription)")
                await loadLeads(reset: true, forceFresh: true)
            }
        }
    }

    private func bulkSuppressChecked() {
        let selected = leads.filter { checkedIds.contains($0.id) }
        guard !selected.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            leads.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        Task {
            do {
                try await api.bulkSuppressLeads(leads: selected)
                showToast("Suppressed \(selected.count) lead(s)")
                _ = try? await api.fetchOverview()
                await loadLeads(reset: true, forceFresh: true)
            } catch {
                Haptics.error()
                showToast("Suppress failed: \(error.localizedDescription)")
                await loadLeads(reset: true, forceFresh: true)
            }
        }
    }

    private func loadLeads(reset: Bool = true, forceFresh: Bool = false) async {
        loadError = nil
        if let route = telemetryRoute {
            isLoading = leads.isEmpty
            do {
                let result = try await api.fetchLeads(
                    query: searchText,
                    telemetryFilter: route.key,
                    limit: 120
                )
                withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                    self.opportunitiesById = [:]
                    self.leads = result
                    self.totalCount = result.count
                    self.hasMore = false
                    self.checkedIds = self.checkedIds.intersection(Set(result.map(\.id)))
                }
            } catch {
                self.loadError = error.localizedDescription
            }
            isLoading = false
            return
        }

        let qp = queueQueryParams(for: activeFilter)
        let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        var keyParts = ["bucket=\(qp.bucket)", "limit=\(pageSize)", "offset=0"]
        if activeSourceCategory != "all" {
            keyParts.append("source_category=\(activeSourceCategory)")
        }
        if !trimmed.isEmpty, let enc = trimmed.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
            keyParts.append("q=\(enc)")
        }
        if qp.whatsappOnly { keyParts.append("whatsapp_only=true") }
        let cacheKey = keyParts.joined(separator: "&")

        // Instant cached render when switching pills, followed by silent refresh
        if !forceFresh, let cached = api.cachedOpportunityPages[cacheKey], reset {
            applyOpportunityPage(cached, append: false)
        }
        isLoading = leads.isEmpty

        do {
            let page = try await api.fetchOpportunityQueue(
                bucket: qp.bucket,
                sourceCategory: activeSourceCategory,
                query: trimmed,
                whatsappOnly: qp.whatsappOnly,
                limit: pageSize,
                offset: 0
            )
            applyOpportunityPage(page, append: false)
            self.loadError = nil
        } catch {
            if leads.isEmpty {
                self.loadError = error.localizedDescription
            } else {
                showToast("Refresh failed: \(error.localizedDescription)")
            }
        }
        isLoading = false
    }

    private func loadMoreOpportunities() async {
        guard telemetryRoute == nil, hasMore, !isLoadingMore else { return }
        isLoadingMore = true
        let qp = queueQueryParams(for: activeFilter)
        let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let page = try await api.fetchOpportunityQueue(
                bucket: qp.bucket,
                sourceCategory: activeSourceCategory,
                query: trimmed,
                whatsappOnly: qp.whatsappOnly,
                limit: pageSize,
                offset: leads.count
            )
            applyOpportunityPage(page, append: true)
        } catch {
            showToast("Load more failed: \(error.localizedDescription)")
        }
        isLoadingMore = false
    }

    private func applyOpportunityPage(_ page: OpportunityQueueResponse, append: Bool) {
        let mapped = page.items.map { $0.asLeadItem() }
        withAnimation(.spring(response: 0.24, dampingFraction: 0.88)) {
            self.bucketCounts = page.bucketCounts
            if let sc = page.sourceCounts {
                self.sourceCounts = sc
            }
            self.totalCount = page.total
            self.hasMore = page.hasMore
            if append {
                let existing = Set(self.leads.map(\.id))
                let fresh = mapped.filter { !existing.contains($0.id) }
                self.leads.append(contentsOf: fresh)
                for item in page.items { self.opportunitiesById[item.id] = item }
            } else {
                self.leads = mapped
                self.opportunitiesById = Dictionary(uniqueKeysWithValues: page.items.map { ($0.id, $0) })
                self.checkedIds = self.checkedIds.intersection(Set(mapped.map(\.id)))
            }
        }
    }

    private func showToast(_ text: String) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { toast = text }
        Task {
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            withAnimation { toast = nil }
        }
    }
}

// MARK: - Lead Detail Sheet with Suppress & Delete

private struct LeadDetailSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    @Environment(\.openURL) var openURL

    let lead: LeadItem
    let onUpdated: () -> Void
    let onContacted: () -> Void
    let onSuppress: () -> Void
    let onDelete: () -> Void

    @State private var dmScript: DMScriptResponse?
    @State private var multichannel: MultichannelScriptsResponse?
    @State private var intelCard: IntelligenceCardResponse?
    @State private var timeline: LeadTimelineResponse?
    @State private var openedExternalChannel: String?
    @State private var lastSuggestedFollowup: FollowupSuggestedDate?
    @State private var selectedChannel: String = "whatsapp" // whatsapp | email | ig | fb
    @State private var quickEmailDraft: QuickEmailDraft?
    @State private var busyAction: String?
    @State private var feedback: String?
    @State private var copiedField: String?
    @State private var sendFlight = 0
    @State private var showLostReasonAlert = false
    @State private var lossReasonDraft = ""

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()
                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        HStack(spacing: 14) {
                            BrandAvatarView(name: lead.businessName, size: 54)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(lead.businessName)
                                    .font(.system(size: 19, weight: .bold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                Text("\(lead.city), \(lead.countryCode)")
                                    .font(.system(size: 13.5, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                                HStack(spacing: 6) {
                                    PillTag(text: lead.needBucket.uppercased(), color: lead.needBucket.lowercased() == "hot" ? ProspectraPalette.emerald : ProspectraPalette.amber)
                                    if let q = lead.qualificationLabel {
                                        PillTag(text: q, color: .white)
                                    }
                                }
                            }
                            Spacer()
                        }
                        .designerCard(radius: 22, padding: 16)

                        VStack(spacing: 12) {
                            tappableEmailRow
                            Divider().background(Color.white.opacity(0.06))
                            tappablePhoneRow
                            Divider().background(Color.white.opacity(0.06))
                            tappableWebsiteRow
                            if let soc = lead.socialUrl, !soc.isEmpty {
                                Divider().background(Color.white.opacity(0.06))
                                tappableSocialRow(soc)
                            }
                            Divider().background(Color.white.opacity(0.06))
                            infoRow(icon: "message.fill", label: "WhatsApp", value: LeadDisplayFormatter.humanWhatsAppStatus(lead.whatsappStatus, capable: lead.whatsappCapable))
                            Divider().background(Color.white.opacity(0.06))
                            infoRow(icon: "clock.fill", label: "Fetched", value: FetchedDateFormatter.label(for: lead.createdAt))
                        }
                        .designerCard(radius: 22, padding: 16)
                        .staggerEntrance(index: 1)

                        HStack(spacing: 9) {
                            Button {
                                runVerifyWhatsApp()
                            } label: {
                                Label(busyAction == "wa" ? "Checking…" : "Verify WA", systemImage: "checkmark.message.fill")
                                    .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(Color.black)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 11.5)
                                    .background(Capsule().fill(ProspectraPalette.emerald))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(busyAction != nil)

                            Button {
                                runAuditWebsite()
                            } label: {
                                Label(busyAction == "site" ? "Auditing…" : "Audit Site", systemImage: "safari.fill")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(Color.black)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 11.5)
                                    .background(Capsule().fill(Color.white))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(busyAction != nil)

                            Button {
                                runGenerateDrafts()
                            } label: {
                                Label(busyAction == "draft" ? "Writing…" : "AI Draft", systemImage: "sparkles")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 11.5)
                                    .liquidGlassCapsule(interactive: true)
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(busyAction != nil)
                        }
                        .staggerEntrance(index: 2)

                        if let feedback {
                            Text(feedback)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.emerald)
                                .padding(.horizontal, 4)
                        }

                        // Cached AI Business Intelligence Card (Confirmed Facts vs Recommendations)
                        if let card = intelCard, let facts = card.confirmedFacts, let recs = card.aiRecommendations {
                            VStack(alignment: .leading, spacing: 10) {
                                HStack(spacing: 8) {
                                    Text("BUSINESS INTELLIGENCE")
                                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                        .tracking(1)
                                        .foregroundStyle(ProspectraPalette.textMuted)
                                    if let conf = card.confidenceScore {
                                        Text("\(conf)%")
                                            .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                            .foregroundStyle(ProspectraPalette.emerald)
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(ProspectraPalette.emerald.opacity(0.14)))
                                    }
                                    Text((card.cacheHit == true) ? "CACHED" : "FRESH")
                                        .font(.system(size: 9, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white.opacity(0.8))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(Capsule().fill(Color.white.opacity(0.10)))
                                    Spacer()
                                    Button {
                                        refreshIntel()
                                    } label: {
                                        Image(systemName: "arrow.clockwise")
                                            .font(.system(size: 11.5, weight: .bold))
                                            .foregroundStyle(.white.opacity(0.85))
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(busyAction != nil)
                                }

                                VStack(alignment: .leading, spacing: 4) {
                                    Text("CONFIRMED FACTS")
                                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white.opacity(0.6))
                                    if let what = facts.whatTheyDo, !what.isEmpty {
                                        Text("• \(what)")
                                            .font(.system(size: 12))
                                            .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.9))
                                    }
                                    if let presence = facts.digitalPresenceSummary, !presence.isEmpty {
                                        Text("• \(presence)")
                                            .font(.system(size: 12))
                                            .foregroundStyle(ProspectraPalette.textSecondary)
                                    }
                                    if let systems = facts.bookingAndContactSystems, !systems.isEmpty {
                                        Text("• Contact: \(systems.joined(separator: ", "))")
                                            .font(.system(size: 11.5))
                                            .foregroundStyle(ProspectraPalette.textSecondary)
                                    }
                                    if let missing = facts.uncertaintiesAndMissing, !missing.isEmpty {
                                        Text("• Uncertain: \(missing[0])")
                                            .font(.system(size: 11.5))
                                            .foregroundStyle(ProspectraPalette.amber)
                                    }
                                }

                                Divider().background(Color.white.opacity(0.06))

                                VStack(alignment: .leading, spacing: 3) {
                                    Text("AI RECOMMENDATION")
                                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                        .foregroundStyle((recs.skipRecommended == true) ? ProspectraPalette.amber : ProspectraPalette.emerald)
                                    if let svc = recs.recommendedService, !svc.isEmpty {
                                        Text(svc)
                                            .font(.system(size: 12.5, weight: .semibold))
                                            .foregroundStyle(.white)
                                    }
                                    if let why = recs.whyRelevant, !why.isEmpty {
                                        Text(why)
                                            .font(.system(size: 11.5))
                                            .foregroundStyle(ProspectraPalette.textSecondary)
                                            .lineLimit(3)
                                    }
                                }
                            }
                            .designerCard(radius: 20, padding: 14)
                        }

                        // Auto-Detected Language Indicator (Zero Manual Selection) + Local Time Window
                        if let mc = multichannel {
                            VStack(alignment: .leading, spacing: 6) {
                                HStack(spacing: 8) {
                                    HStack(spacing: 5) {
                                        Image(systemName: "globe")
                                            .font(.system(size: 11, weight: .semibold))
                                            .foregroundStyle(ProspectraPalette.emerald)
                                        Text("AUTO · \((mc.detectedLanguage ?? mc.languageName).uppercased())")
                                            .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                            .tracking(0.8)
                                            .foregroundStyle(.white)
                                        if let conf = mc.confidenceScore {
                                            Text("\(conf)%")
                                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                                .foregroundStyle(ProspectraPalette.emerald)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(ProspectraPalette.emerald.opacity(0.14)))
                                        }
                                    }
                                    Spacer()
                                    if let tz = LocalTimeHelper.badge(for: lead.timezone) {
                                        HStack(spacing: 4) {
                                            Circle()
                                                .fill(tz.isOpen ? ProspectraPalette.emerald : ProspectraPalette.textMuted)
                                                .frame(width: 6, height: 6)
                                            Text(tz.text)
                                                .font(.system(size: 10.5, weight: .semibold))
                                        }
                                        .foregroundStyle(tz.isOpen ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                                    }
                                }
                                if let reason = mc.detectionReason, !reason.isEmpty {
                                    Text(reason)
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                        .lineLimit(2)
                                }
                            }
                            .designerCard(radius: 18, padding: 13)
                        }

                        if let mc = multichannel {
                            let activeBody: String = {
                                switch selectedChannel {
                                case "email": return mc.emailBody
                                case "ig": return mc.instagramDm
                                case "fb": return mc.facebookMessage
                                default: return mc.whatsappMessage
                                }
                            }()
                            VStack(alignment: .leading, spacing: 11) {
                                HStack {
                                    Text("4-CHANNEL COPY · \(mc.languageName.uppercased())")
                                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                        .tracking(1)
                                        .foregroundStyle(ProspectraPalette.textMuted)
                                    Spacer()
                                    HStack(spacing: 8) {
                                        Button {
                                            regenerateChannelCopy()
                                        } label: {
                                            Label(busyAction == "regen" ? "…" : "New", systemImage: "arrow.clockwise")
                                                .font(.system(size: 11.5, weight: .semibold))
                                                .foregroundStyle(ProspectraPalette.textSecondary)
                                        }
                                        .buttonStyle(.plain)
                                        .disabled(busyAction != nil)

                                        Button {
                                            UIPasteboard.general.string = activeBody
                                            Haptics.success()
                                            feedback = "Copied \(selectedChannel.uppercased()) message"
                                        } label: {
                                            Label("Copy", systemImage: "doc.on.doc")
                                                .font(.system(size: 12, weight: .semibold))
                                                .foregroundStyle(.white)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }

                                if let angleReason = mc.angleReason, !angleReason.isEmpty {
                                    HStack(alignment: .top, spacing: 6) {
                                        Image(systemName: (mc.skipRecommended == true) ? "hand.raised.fill" : "scope")
                                            .font(.system(size: 10.5, weight: .bold))
                                            .foregroundStyle((mc.skipRecommended == true) ? ProspectraPalette.amber : ProspectraPalette.emerald)
                                            .padding(.top, 2)
                                        VStack(alignment: .leading, spacing: 2) {
                                            HStack(spacing: 6) {
                                                Text((mc.outreachAngle ?? mc.salesAngle).replacingOccurrences(of: "_", with: " "))
                                                    .font(.system(size: 10, weight: .bold, design: .rounded))
                                                    .foregroundStyle((mc.skipRecommended == true) ? ProspectraPalette.amber : ProspectraPalette.modernGreenMint)
                                                if let qs = mc.qualityScore {
                                                    Text("Q\(qs)")
                                                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                                        .foregroundStyle(.white.opacity(0.85))
                                                        .padding(.horizontal, 5)
                                                        .padding(.vertical, 1)
                                                        .background(Capsule().fill(Color.white.opacity(0.12)))
                                                }
                                            }
                                            Text(angleReason)
                                                .font(.system(size: 11, weight: .medium))
                                                .foregroundStyle(ProspectraPalette.textSecondary)
                                                .lineLimit(3)
                                        }
                                    }
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 7)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(0.05)))
                                }

                                HStack(spacing: 6) {
                                    ForEach([("whatsapp", "WA"), ("email", "Email"), ("ig", "IG DM"), ("fb", "FB DM")], id: \.0) { key, label in
                                        let active = selectedChannel == key
                                        Button {
                                            Haptics.tap()
                                            selectedChannel = key
                                        } label: {
                                            Text(label)
                                                .font(.system(size: 11.5, weight: .bold, design: .rounded))
                                                .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                                .frame(maxWidth: .infinity)
                                                .padding(.vertical, 6.5)
                                                .background(Capsule().fill(active ? Color.white : ProspectraPalette.surfaceHigh))
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }

                                if selectedChannel == "email" {
                                    Text("Subject: \(mc.emailSubject)")
                                        .font(.system(size: 12.5, weight: .bold))
                                        .foregroundStyle(.white)
                                }

                                Text(activeBody)
                                    .font(.system(size: 14))
                                    .lineSpacing(4)
                                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.92))

                                if let proj = mc.matchedPortfolio, let pUrl = URL(string: proj.url) {
                                    Button {
                                        Haptics.tap()
                                        openURL(pUrl)
                                    } label: {
                                        HStack(spacing: 6) {
                                            Image(systemName: "link.circle.fill")
                                                .font(.system(size: 13))
                                                .foregroundStyle(ProspectraPalette.emerald)
                                            Text("Matched proof: \(proj.name)")
                                                .font(.system(size: 11.5, weight: .semibold))
                                                .foregroundStyle(ProspectraPalette.modernGreenMint)
                                            Spacer()
                                            Image(systemName: "arrow.up.right")
                                                .font(.system(size: 10, weight: .bold))
                                                .foregroundStyle(ProspectraPalette.textMuted)
                                        }
                                        .padding(.horizontal, 11)
                                        .padding(.vertical, 8)
                                        .background(RoundedRectangle(cornerRadius: 12).fill(ProspectraPalette.emerald.opacity(0.10)))
                                    }
                                    .buttonStyle(.plain)
                                }

                                HStack(spacing: 8) {
                                    Button {
                                        Haptics.tap()
                                        quickEmailDraft = QuickEmailDraft(
                                            leadId: lead.id,
                                            businessName: lead.businessName,
                                            initialTo: lead.primaryEmail ?? "",
                                            initialSubject: mc.emailSubject,
                                            initialBody: mc.emailBody
                                        )
                                    } label: {
                                        Label("Send Email", systemImage: "paperplane.fill")
                                            .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                            .foregroundStyle(Color.black)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 12)
                                            .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                            .metallicShimmer()
                                    }
                                    .buttonStyle(TactileButtonStyle())

                                    if let urlStr = mc.whatsappSendUrl, let url = URL(string: urlStr) {
                                        Button {
                                            Haptics.impact()
                                            openedExternalChannel = "whatsapp"
                                            openURL(url)
                                        } label: {
                                            Label("WhatsApp", systemImage: "message.fill")
                                                .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .padding(.horizontal, 16)
                                                .padding(.vertical, 12)
                                                .liquidGlassCapsule(interactive: true)
                                        }
                                        .buttonStyle(TactileButtonStyle())
                                    }
                                }
                                .padding(.top, 2)

                                if selectedChannel != "email" || openedExternalChannel != nil {
                                    let confirmCh: String = {
                                        switch selectedChannel {
                                        case "ig": return "instagram"
                                        case "fb": return "facebook"
                                        default: return "whatsapp"
                                        }
                                    }()
                                    Button {
                                        confirmManualSent(channel: confirmCh, body: activeBody)
                                    } label: {
                                        HStack(spacing: 6) {
                                            Image(systemName: "checkmark.circle.fill")
                                            Text(busyAction == "confirm_sent" ? "Recording…" : "I Sent This on \(confirmCh.capitalized) (Log & Track)")
                                        }
                                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                                        .foregroundStyle(ProspectraPalette.emerald)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 9.5)
                                        .background(Capsule().fill(ProspectraPalette.emerald.opacity(0.12)))
                                    }
                                    .buttonStyle(TactileButtonStyle())
                                    .disabled(busyAction != nil)
                                }

                                if let sug = lastSuggestedFollowup {
                                    Button {
                                        scheduleQuickFollowup(dueAt: sug.dueAt, channel: selectedChannel == "ig" ? "instagram" : (selectedChannel == "fb" ? "facebook" : "whatsapp"), note: "Follow up on outreach")
                                    } label: {
                                        HStack(spacing: 6) {
                                            Image(systemName: "calendar.badge.plus")
                                            Text("Schedule follow-up · \(sug.dueLocalLabel)")
                                                .lineLimit(1)
                                        }
                                        .font(.system(size: 11.5, weight: .semibold))
                                        .foregroundStyle(.white)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 8)
                                        .background(RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(0.08)))
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .designerCard(radius: 22, padding: 16)
                        } else if let dm = dmScript {
                            VStack(alignment: .leading, spacing: 10) {
                                HStack {
                                    Text("PERSONALIZED DM SCRIPT")
                                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                        .tracking(1)
                                        .foregroundStyle(ProspectraPalette.textMuted)
                                    Spacer()
                                    Button {
                                        UIPasteboard.general.string = dm.script
                                        Haptics.success()
                                        feedback = "Script copied to clipboard"
                                    } label: {
                                        Label("Copy", systemImage: "doc.on.doc")
                                            .font(.system(size: 12, weight: .semibold))
                                            .foregroundStyle(.white)
                                    }
                                    .buttonStyle(.plain)
                                }

                                Text(dm.script)
                                    .font(.system(size: 14))
                                    .lineSpacing(4)
                                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.9))

                                HStack(spacing: 8) {
                                    Button {
                                        Haptics.tap()
                                        quickEmailDraft = QuickEmailDraft(
                                            leadId: lead.id,
                                            businessName: lead.businessName,
                                            initialTo: lead.primaryEmail ?? "",
                                            initialSubject: "Quick idea for \(lead.businessName)",
                                            initialBody: dm.script
                                        )
                                    } label: {
                                        Label("Send Email", systemImage: "paperplane.fill")
                                            .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                            .foregroundStyle(Color.black)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 12)
                                            .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                            .metallicShimmer()
                                    }
                                    .buttonStyle(TactileButtonStyle())

                                    if let urlStr = dm.whatsappSendUrl, let url = URL(string: urlStr) {
                                        Button {
                                            Haptics.impact()
                                            openURL(url)
                                        } label: {
                                            Label("WhatsApp", systemImage: "message.fill")
                                                .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .padding(.horizontal, 16)
                                                .padding(.vertical, 12)
                                                .liquidGlassCapsule(interactive: true)
                                        }
                                        .buttonStyle(TactileButtonStyle())
                                    }
                                }
                                .padding(.top, 4)
                            }
                            .designerCard(radius: 22, padding: 16)
                        }

                        // Phase 8: Unified Outreach Timeline, Outcomes & Follow-Up Scheduler
                        if let tl = timeline {
                            outreachTimelineCard(tl)
                        }

                        // Suppress & Delete Lead Actions
                        HStack(spacing: 10) {
                            Button {
                                onSuppress()
                                dismiss()
                            } label: {
                                Label("Suppress Lead", systemImage: "hand.raised.slash.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.amber)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.amber.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())

                            Button {
                                onDelete()
                                dismiss()
                            } label: {
                                Label("Delete Lead", systemImage: "trash.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.coral)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.coral.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                    }
                    .padding(18)
                }

                PaperplaneFlightOverlay(trigger: sendFlight)
            }
            .navigationTitle("Lead Profile")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        .task {
            async let dmTask = try? api.fetchDMScript(leadId: lead.id)
            async let mcTask = try? api.fetchMultichannelScripts(leadId: lead.id)
            async let icTask = try? api.fetchIntelligenceCard(leadId: lead.id)
            async let tlTask = try? api.fetchLeadTimeline(leadId: lead.id)
            dmScript = await dmTask
            multichannel = await mcTask
            intelCard = await icTask
            timeline = await tlTask
        }
        .alert("Why was this lead lost?", isPresented: $showLostReasonAlert) {
            TextField("Reason", text: $lossReasonDraft)
            Button("Cancel", role: .cancel) { lossReasonDraft = "" }
            Button("Mark Lost", role: .destructive) {
                let reason = lossReasonDraft.trimmingCharacters(in: .whitespacesAndNewlines)
                lossReasonDraft = ""
                submitOutcome("lost", lossReason: reason)
            }
            .disabled(lossReasonDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } message: {
            Text("A reason is required so you can learn from lost opportunities.")
        }
        .sheet(item: $quickEmailDraft) { qd in
            QuickSendEmailSheet(draft: qd) { sentTo in
                sendFlight += 1
                feedback = "Email sent to \(sentTo) · moved to Sent tab"
                onContacted()
            }
        }
    }

    private func normalizedURL(_ raw: String?) -> URL? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let withScheme = raw.lowercased().hasPrefix("http") ? raw : "https://\(raw)"
        return URL(string: withScheme)
    }

    private func flashCopy(_ field: String, value: String, label: String) {
        UIPasteboard.general.string = value
        Haptics.success()
        withAnimation(.spring(response: 0.28, dampingFraction: 0.68)) {
            copiedField = field
            feedback = "Copied \(label): \(value)"
        }
        Task {
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            withAnimation(.easeOut(duration: 0.25)) {
                if copiedField == field { copiedField = nil }
            }
        }
    }

    @ViewBuilder
    private var tappableEmailRow: some View {
        if let em = lead.primaryEmail, !em.isEmpty {
            HStack(spacing: 10) {
                Button {
                    flashCopy("email", value: em, label: "email")
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: copiedField == "email" ? "checkmark.circle.fill" : "envelope.fill")
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(copiedField == "email" ? ProspectraPalette.emerald : .white)
                            .contentTransition(.symbolEffect(.replace))
                            .frame(width: 22)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Email · Tap to copy")
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                            Text(em)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(copiedField == "email" ? ProspectraPalette.emerald : .white)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        Image(systemName: copiedField == "email" ? "checkmark" : "doc.on.doc")
                            .font(.system(size: 11.5, weight: .bold))
                            .foregroundStyle(copiedField == "email" ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(TactileButtonStyle(scale: 0.98))

                Button {
                    Haptics.tap()
                    quickEmailDraft = QuickEmailDraft(
                        leadId: lead.id,
                        businessName: lead.businessName,
                        initialTo: em,
                        initialSubject: multichannel?.emailSubject ?? "Quick idea for \(lead.businessName)",
                        initialBody: multichannel?.emailBody ?? dmScript?.script ?? ""
                    )
                } label: {
                    Image(systemName: "paperplane.fill")
                        .font(.system(size: 12, weight: .bold))
                        .foregroundStyle(Color.black)
                        .frame(width: 32, height: 30)
                        .background(Capsule().fill(ProspectraPalette.emerald))
                }
                .buttonStyle(TactileButtonStyle())
            }
        } else {
            infoRow(icon: "envelope.fill", label: "Email", value: "None found")
        }
    }

    @ViewBuilder
    private var tappablePhoneRow: some View {
        if let ph = lead.phone, !ph.isEmpty {
            HStack(spacing: 10) {
                Button {
                    flashCopy("phone", value: ph, label: "number")
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: copiedField == "phone" ? "checkmark.circle.fill" : "phone.fill")
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(copiedField == "phone" ? ProspectraPalette.emerald : .white)
                            .contentTransition(.symbolEffect(.replace))
                            .frame(width: 22)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Phone · Tap to copy")
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                            Text(ph)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(copiedField == "phone" ? ProspectraPalette.emerald : .white)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        Image(systemName: copiedField == "phone" ? "checkmark" : "doc.on.doc")
                            .font(.system(size: 11.5, weight: .bold))
                            .foregroundStyle(copiedField == "phone" ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(TactileButtonStyle(scale: 0.98))

                let digits = ph.filter { $0.isNumber || $0 == "+" }
                if !digits.isEmpty, let telURL = URL(string: "tel://\(digits)") {
                    Button {
                        Haptics.tap()
                        openURL(telURL)
                    } label: {
                        Image(systemName: "phone.arrow.up.right.fill")
                            .font(.system(size: 12, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 32, height: 30)
                            .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                    }
                    .buttonStyle(TactileButtonStyle())
                }
            }
        } else {
            infoRow(icon: "phone.fill", label: "Phone", value: "None")
        }
    }

    @ViewBuilder
    private var tappableWebsiteRow: some View {
        if let rawSite = lead.websiteUrl, let url = normalizedURL(rawSite) {
            HStack(spacing: 8) {
                Button {
                    Haptics.tap()
                    openURL(url)
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "safari.fill")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.modernGreen)
                            .frame(width: 22)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Website · Tap for Safari")
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                            Text(url.host ?? rawSite)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.modernGreenMint)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(TactileButtonStyle(scale: 0.98))

                Button {
                    flashCopy("site", value: url.absoluteString, label: "website")
                } label: {
                    Image(systemName: copiedField == "site" ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 11.5, weight: .bold))
                        .foregroundStyle(copiedField == "site" ? ProspectraPalette.emerald : .white)
                        .frame(width: 32, height: 30)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                }
                .buttonStyle(TactileButtonStyle())

                ShareLink(item: url) {
                    Image(systemName: "square.and.arrow.up")
                        .font(.system(size: 11.5, weight: .bold))
                        .foregroundStyle(.white)
                        .frame(width: 32, height: 30)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                }
            }
        } else {
            infoRow(icon: "globe", label: "Website", value: lead.websiteStatus ?? "No website")
        }
    }

    @ViewBuilder
    private func tappableSocialRow(_ rawSoc: String) -> some View {
        if let url = normalizedURL(rawSoc) {
            HStack(spacing: 8) {
                Button {
                    Haptics.tap()
                    openURL(url)
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "link")
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(.white)
                            .frame(width: 22)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Profile / Listing · Tap for Safari")
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textMuted)
                            Text(url.host ?? rawSoc)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(TactileButtonStyle(scale: 0.98))

                Button {
                    flashCopy("social", value: url.absoluteString, label: "link")
                } label: {
                    Image(systemName: copiedField == "social" ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 11.5, weight: .bold))
                        .foregroundStyle(copiedField == "social" ? ProspectraPalette.emerald : .white)
                        .frame(width: 32, height: 30)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                }
                .buttonStyle(TactileButtonStyle())

                ShareLink(item: url) {
                    Image(systemName: "square.and.arrow.up")
                        .font(.system(size: 11.5, weight: .bold))
                        .foregroundStyle(.white)
                        .frame(width: 32, height: 30)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                }
            }
        }
    }

    private func refreshIntel() {
        busyAction = "intel"
        Haptics.impact()
        Task {
            do {
                intelCard = try await api.refreshIntelligenceCard(leadId: lead.id)
                Haptics.success()
                feedback = "Intelligence card refreshed"
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func regenerateChannelCopy() {
        busyAction = "regen"
        Haptics.impact()
        Task {
            do {
                let fresh = try await api.regenerateMultichannelScripts(leadId: lead.id)
                multichannel = fresh
                Haptics.success()
                feedback = "Generated fresh outreach variant (no re-research needed)"
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func runGenerateDrafts() {
        busyAction = "draft"
        Haptics.impact()
        Task {
            do {
                try await api.regenerateLeadDrafts(leadId: lead.id)
                Haptics.success()
                feedback = "Fresh AI outreach sequence generated in Queue!"
                onUpdated()
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func infoRow(icon: String, label: String, value: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(.system(size: 13.5, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 22)
            Text(label)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(ProspectraPalette.textSecondary)
            Spacer()
            Text(value)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(ProspectraPalette.textPrimary)
                .lineLimit(1)
        }
    }

    private func outreachTimelineCard(_ tl: LeadTimelineResponse) -> some View {
        let openFollowups = tl.followups.filter { $0.status == "scheduled" }
        let quickOutcomes = tl.allowedNextOutcomes.filter { ["replied", "interested", "meeting", "proposal", "won", "lost", "not_interested"].contains($0) }
        return VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 8) {
                Text("OUTREACH & FOLLOW-UPS")
                    .font(.system(size: 10.5, weight: .bold, design: .rounded))
                    .tracking(1)
                    .foregroundStyle(ProspectraPalette.textMuted)
                Spacer()
                PillTag(
                    text: tl.canonicalStage.replacingOccurrences(of: "_", with: " ").uppercased(),
                    color: (["won", "replied", "interested", "meeting", "proposal"].contains(tl.canonicalStage)) ? ProspectraPalette.emerald : (tl.canonicalStage == "bounced" || tl.canonicalStage == "failed" ? ProspectraPalette.coral : .white)
                )
            }

            if let reason = tl.lossReason, !reason.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    Text("LOST REASON")
                        .font(.system(size: 9, weight: .bold, design: .rounded))
                        .tracking(0.8)
                        .foregroundStyle(ProspectraPalette.textMuted)
                    Text(reason)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }
            }

            // Quick Follow-Up Scheduling (timezone-aware via server)
            HStack(spacing: 8) {
                Button {
                    scheduleQuickFollowup(dueAt: tl.suggestedFollowup.dueAt, channel: lead.whatsappCapable == true ? "whatsapp" : "email", note: "Follow-up (+3 biz days)")
                } label: {
                    Label("Follow up +3d", systemImage: "calendar.badge.plus")
                        .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .background(Capsule().fill(Color.white.opacity(0.09)))
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(busyAction != nil)

                Button {
                    let sevenDays = ISO8601DateFormatter().string(from: Date().addingTimeInterval(7 * 86400))
                    scheduleQuickFollowup(dueAt: sevenDays, channel: lead.whatsappCapable == true ? "whatsapp" : "email", note: "Follow-up (+7 days)")
                } label: {
                    Label("Follow up +7d", systemImage: "clock.badge.plus")
                        .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .background(Capsule().fill(Color.white.opacity(0.09)))
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(busyAction != nil)
            }

            if !quickOutcomes.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(quickOutcomes, id: \.self) { oc in
                            Button {
                                applyOutcome(oc)
                            } label: {
                                Text(oc.replacingOccurrences(of: "_", with: " ").capitalized)
                                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                                    .foregroundStyle(oc == "won" || oc == "replied" ? ProspectraPalette.emerald : (oc == "not_interested" ? ProspectraPalette.amber : ProspectraPalette.textSecondary))
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, 5.5)
                                    .background(Capsule().fill(Color.white.opacity(0.07)))
                            }
                            .buttonStyle(.plain)
                            .disabled(busyAction != nil)
                        }
                    }
                }
            }

            if !openFollowups.isEmpty {
                VStack(spacing: 7) {
                    ForEach(openFollowups) { fu in
                        HStack(spacing: 8) {
                            Image(systemName: fu.isOverdue ? "exclamationmark.circle.fill" : "calendar")
                                .font(.system(size: 12))
                                .foregroundStyle(fu.isOverdue ? ProspectraPalette.coral : ProspectraPalette.amber)
                            VStack(alignment: .leading, spacing: 1) {
                                Text("\(fu.channel.capitalized) · \(fu.dueLocalLabel)")
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .foregroundStyle(fu.isOverdue ? ProspectraPalette.coral : .white)
                                Text(fu.note)
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(ProspectraPalette.textMuted)
                                    .lineLimit(1)
                            }
                            Spacer()
                            Button("Done") { actOnFollowup(fu.id, action: "complete") }
                                .font(.system(size: 10.5, weight: .bold))
                                .foregroundStyle(ProspectraPalette.emerald)
                                .buttonStyle(.plain)
                            Button("Cancel") { actOnFollowup(fu.id, action: "cancel") }
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.textMuted)
                                .buttonStyle(.plain)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 7)
                        .background(RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(0.05)))
                    }
                }
            }

            if !tl.items.isEmpty {
                Divider().background(Color.white.opacity(0.06))
                VStack(alignment: .leading, spacing: 7) {
                    ForEach(tl.items.prefix(8)) { ev in
                        HStack(alignment: .top, spacing: 8) {
                            Text(ev.channel.prefix(2).uppercased())
                                .font(.system(size: 9, weight: .bold, design: .rounded))
                                .foregroundStyle(.white.opacity(0.85))
                                .frame(width: 24, height: 20)
                                .background(RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(0.10)))
                            VStack(alignment: .leading, spacing: 1) {
                                HStack(spacing: 6) {
                                    Text(ev.title)
                                        .font(.system(size: 11.5, weight: .semibold))
                                        .foregroundStyle(.white)
                                        .lineLimit(1)
                                    Spacer()
                                    Text(ev.status.replacingOccurrences(of: "_", with: " ").uppercased())
                                        .font(.system(size: 8.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(ev.status == "bounced" || ev.status == "failed" || ev.status == "overdue" ? ProspectraPalette.coral : (ev.status == "replied" || ev.status == "won" || ev.status == "sent" ? ProspectraPalette.emerald : ProspectraPalette.textMuted))
                                }
                                if !ev.body.isEmpty {
                                    Text(ev.body)
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                        .lineLimit(2)
                                }
                                if let err = ev.errorMessage, !err.isEmpty {
                                    Text(err)
                                        .font(.system(size: 10))
                                        .foregroundStyle(ProspectraPalette.coral)
                                        .lineLimit(2)
                                }
                            }
                        }
                    }
                }
            } else {
                Text("No outreach logged yet. Opening WhatsApp never marks a message as sent.")
                    .font(.system(size: 11))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }
        }
        .designerCard(radius: 22, padding: 15)
    }

    private func confirmManualSent(channel: String, body: String) {
        busyAction = "confirm_sent"
        Haptics.impact()
        Task {
            do {
                let res = try await api.confirmManualOutreachSent(leadId: lead.id, channel: channel, body: body)
                lastSuggestedFollowup = res.suggestedFollowup
                feedback = res.duplicatePrevented
                    ? "Already logged as sent (\(channel.capitalized))"
                    : "Marked \(channel.capitalized) sent · follow-up suggested"
                Haptics.success()
                timeline = try? await api.fetchLeadTimeline(leadId: lead.id)
                onContacted()
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func scheduleQuickFollowup(dueAt: String, channel: String, note: String) {
        busyAction = "followup"
        Task {
            do {
                let res = try await api.scheduleFollowup(leadId: lead.id, channel: channel, dueAt: dueAt, note: note)
                lastSuggestedFollowup = nil
                feedback = (res.duplicatePrevented == true)
                    ? "Follow-up already scheduled near that time"
                    : "Follow-up scheduled for \(res.followup.dueLocalLabel)"
                Haptics.success()
                timeline = try? await api.fetchLeadTimeline(leadId: lead.id)
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func actOnFollowup(_ followupId: String, action: String) {
        busyAction = "followup"
        Task {
            do {
                _ = try await api.updateFollowup(leadId: lead.id, followupId: followupId, action: action)
                feedback = "Follow-up \(action == "complete" ? "completed" : "cancelled")"
                Haptics.success()
                timeline = try? await api.fetchLeadTimeline(leadId: lead.id)
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func applyOutcome(_ outcome: String) {
        guard outcome == "lost" else {
            submitOutcome(outcome)
            return
        }
        lossReasonDraft = ""
        showLostReasonAlert = true
    }

    private func submitOutcome(_ outcome: String, lossReason: String? = nil) {
        let nextActions = [
            "interested": "Follow up with interested lead",
            "meeting": "Prepare for or follow up after meeting",
            "proposal": "Follow up on proposal",
        ]
        busyAction = "outcome"
        Task {
            do {
                let res = try await api.updateOutreachOutcome(
                    leadId: lead.id,
                    outcome: outcome,
                    lossReason: lossReason,
                    nextAction: nextActions[outcome],
                    nextActionChannel: nextActions[outcome] == nil ? nil : (lead.whatsappCapable == true ? "whatsapp" : "email")
                )
                feedback = "Outcome updated: \(res.canonicalStage.replacingOccurrences(of: "_", with: " "))"
                Haptics.success()
                timeline = try? await api.fetchLeadTimeline(leadId: lead.id)
                onContacted()
            } catch {
                Haptics.error()
                feedback = error.localizedDescription
            }
            busyAction = nil
        }
    }

    private func runVerifyWhatsApp() {
        busyAction = "wa"
        Task {
            if let res = try? await api.verifyWhatsApp(leadId: lead.id) {
                Haptics.success()
                feedback = "WhatsApp: \(LeadDisplayFormatter.humanWhatsAppStatus(res.whatsappStatus, capable: res.whatsappCapable))"
                onUpdated()
            } else {
                Haptics.error()
            }
            busyAction = nil
        }
    }

    private func runAuditWebsite() {
        busyAction = "site"
        Task {
            if let res = try? await api.researchWebsite(leadId: lead.id) {
                Haptics.success()
                feedback = "Website status: \(res.websiteStatus ?? "Updated")"
                onUpdated()
            } else {
                Haptics.error()
            }
            busyAction = nil
        }
    }
}

private enum LeadDisplayFormatter {
    static func isWhatsAppVerified(_ raw: String?) -> Bool {
        let s = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !s.isEmpty,
              !s.contains("unverified"),
              !s.contains("not_"),
              !s.contains("failed"),
              !s.contains("no_phone") else {
            return false
        }
        return s.contains("verified")
            || s.contains("confirmed")
            || s.contains("active")
            || s.contains("reachable")
            || s.contains("live")
    }

    static func humanWhatsAppStatus(_ raw: String?, capable: Bool?) -> String {
        let s = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch s {
        case "verified_active", "verified", "wa_verified":
            return "Verified active"
        case "us_ca_office_unverified":
            return "Unverified (US/CA office line)"
        case "us_ca_mobile_unverified":
            return "Unverified (US/CA number)"
        case "uk_mobile_unverified":
            return "Unverified (UK mobile)"
        case "landline_unverified", "office_unverified":
            return "Unverified (landline/office)"
        case "no_phone", "":
            return (capable == true) ? "Unverified number" : "No phone listed"
        case "not_on_whatsapp", "wa_not_found":
            return "Not on WhatsApp"
        default:
            let cleaned = s.replacingOccurrences(of: "_", with: " ").capitalized
            return cleaned.isEmpty ? "Unverified" : cleaned
        }
    }
}
