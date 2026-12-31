import SwiftUI

// MARK: - Self-Serve Campaigns & Pipeline Generator Studio
// Pure Black Apple Monochrome + Native Clear iOS 26 Liquid Glass

struct CampaignsView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    var openBuilderOnAppear: Bool = false
    var onDataChanged: (() -> Void)? = nil

    @State private var campaigns: [CampaignItem] = []
    @State private var presets: PresetsResponse?
    @State private var activeJob: JobStatusResponse?
    @State private var recentJobs: [JobStatusResponse] = []
    @State private var isLoading = true
    @State private var showBuilder = false
    @State private var burstTrigger = 0
    @State private var toast: String?
    @State private var jobPollTask: Task<Void, Never>?
    @State private var shimmerPhase: CGFloat = -0.75
    @State private var cachedTotals: (leads: Int, drafts: Int, active: Int) = (0, 0, 0)
    @State private var didHydrateCache = false

    private static let stepDefs: [(String, String, String)] = [
        ("discover", "Discover", "magnifyingglass"),
        ("scan", "Audit", "globe.badge.chevron.backward"),
        ("enrich-reviews", "Reviews", "star.fill"),
        ("find-emails", "Emails", "at"),
        ("generate-drafts", "Drafts", "sparkles"),
    ]

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(spacing: 16) {
                        headerSection

                        // Live Animated Generation Job Banner
                        if let job = activeJob {
                            liveJobCard(job)
                                .transition(.asymmetric(
                                    insertion: .scale(scale: 0.92).combined(with: .opacity),
                                    removal: .opacity
                                ))
                        }

                        if isLoading && campaigns.isEmpty {
                            LuxuryPreloaderView()
                                .padding(.top, 24)
                        } else if campaigns.isEmpty {
                            emptyCampaignsCard
                                .staggerEntrance(index: 0)
                        } else {
                            // Summary Strip (precomputed totals — zero repeated O(N) reduce on every tick)
                            statsStrip

                            // Equatable Campaign Cards (skip re-diffing unaffected rows + no per-row shimmer/3D!)
                            LazyVStack(spacing: 12) {
                                let runningCampaignId = (activeJob != nil && !activeJob!.isFinished) ? activeJob!.campaignId : nil
                                ForEach(campaigns) { camp in
                                    SwipeActionsRow(
                                        onDelete: { deleteCampaign(camp) }
                                    ) {
                                        CampaignCardRow(
                                            camp: camp,
                                            isThisRunning: runningCampaignId == camp.id,
                                            onRunPipeline: { launchPipeline(for: camp) },
                                            onRunStep: { stepKey, title in launchStep(for: camp, step: stepKey, label: title) },
                                            onDelete: { deleteCampaign(camp) }
                                        )
                                        .equatable()
                                    }
                                }
                            }
                        }

                        if !recentJobs.isEmpty {
                            recentJobsSection
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 10)
                    .padding(.bottom, 40)
                }
                .refreshable {
                    Haptics.tap()
                    await loadAll()
                }

                SparkleBurstOverlay(trigger: burstTrigger)
            }
            .navigationBarHidden(true)
            .overlay(alignment: .top) {
                if let toast {
                    HStack(spacing: 8) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(ProspectraPalette.emerald)
                        Text(toast)
                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(.white)
                    }
                    .padding(.horizontal, 15)
                    .padding(.vertical, 9)
                    .liquidGlassCapsule(interactive: false)
                    .padding(.top, 8)
                    .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .sheet(isPresented: $showBuilder) {
                NewCampaignBuilderSheet(presets: presets) { created, launchNow in
                    showBuilder = false
                    await loadAll()
                    onDataChanged?()
                    if launchNow, let first = created.first {
                        launchPipeline(for: first)
                    } else if !created.isEmpty {
                        burstTrigger += 1
                        showToast("Created \(created.count) campaign(s)")
                    }
                }
            }
        }
        .task {
            // Instant first frame from in-memory cache (0ms perceived open), then silent refresh
            if !didHydrateCache {
                didHydrateCache = true
                if !api.cachedCampaigns.isEmpty {
                    campaigns = api.cachedCampaigns
                    recomputeTotals()
                    isLoading = false
                }
                if let p = api.cachedPresets {
                    presets = p
                }
                if !api.cachedRecentJobs.isEmpty {
                    recentJobs = api.cachedRecentJobs
                }
            }
            if openBuilderOnAppear {
                try? await Task.sleep(nanoseconds: 140_000_000)
                showBuilder = true
            }
            await loadAll()
        }
        .onDisappear {
            jobPollTask?.cancel()
        }
    }

    // MARK: - Header

    private var headerSection: some View {
        HStack(spacing: 10) {
            Button {
                Haptics.tap()
                dismiss()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 34, height: 34)
                    .liquidGlassCapsule(interactive: true)
            }
            .buttonStyle(TactileButtonStyle())

            VStack(alignment: .leading, spacing: 2) {
                Text("Campaign Studio")
                    .font(.system(size: 22, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                Text("\(campaigns.count) market(s) · Web & Mobile Apps")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .contentTransition(.numericText())
            }

            Spacer()

            if !campaigns.isEmpty {
                Button {
                    clearUnapproved()
                } label: {
                    Image(systemName: "trash")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.coral)
                        .frame(width: 34, height: 34)
                        .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                }
                .buttonStyle(TactileButtonStyle())
            }

            Button {
                Haptics.impact()
                showBuilder = true
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "plus")
                        .font(.system(size: 12, weight: .black))
                    Text("New")
                        .font(.system(size: 12.5, weight: .bold, design: .rounded))
                }
                .foregroundStyle(Color.black)
                .padding(.horizontal, 14)
                .padding(.vertical, 8.5)
                .background(Capsule().fill(Color.white))
                .metallicShimmer()
            }
            .buttonStyle(TactileButtonStyle())
        }
    }

    // MARK: - Live Job Progress Card

    private func liveJobCard(_ job: JobStatusResponse) -> some View {
        let pct = Double(max(0, min(job.percent, 100))) / 100.0
        let running = !job.isFinished

        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                if running {
                    OrbitalRadarRing(size: 32, color: .white)
                } else {
                    ZStack {
                        Circle()
                            .fill((job.isSuccess ? ProspectraPalette.emerald : ProspectraPalette.coral).opacity(0.18))
                            .frame(width: 32, height: 32)
                        Image(systemName: job.isSuccess ? "checkmark" : "xmark")
                            .font(.system(size: 13, weight: .black))
                            .foregroundStyle(job.isSuccess ? ProspectraPalette.emerald : ProspectraPalette.coral)
                    }
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text(job.stageLabel ?? job.title ?? "Running Pipeline")
                        .font(.system(size: 14, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Text(job.detail ?? job.error ?? (running ? "Discovering & drafting…" : "Finished"))
                        .font(.system(size: 11.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(2)
                }

                Spacer()

                AnimatedCountText(
                    value: job.percent,
                    font: .system(size: 18, weight: .bold, design: .rounded),
                    color: job.isSuccess ? ProspectraPalette.emerald : .white
                )
                Text("%")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }

            // Crisp White Animated Progress Slider
            GeometryReader { geo in
                let fillW = max(8, geo.size.width * pct)
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.white.opacity(0.12))
                    Capsule()
                        .fill(
                            job.isFinished
                                ? (job.isSuccess ? ProspectraPalette.emerald : ProspectraPalette.coral)
                                : Color.white
                        )
                        .frame(width: fillW)
                        .overlay {
                            if running {
                                Capsule()
                                    .fill(
                                        LinearGradient(
                                            colors: [.clear, Color.white.opacity(0.95), .clear],
                                            startPoint: .leading,
                                            endPoint: .trailing
                                        )
                                    )
                                    .frame(width: 44)
                                    .offset(x: shimmerPhase * fillW)
                            }
                        }
                        .clipShape(Capsule())
                        .animation(.spring(response: 0.45, dampingFraction: 0.8), value: pct)
                }
            }
            .frame(height: 5)
            .onAppear {
                withAnimation(.easeInOut(duration: 1.5).repeatForever(autoreverses: false)) {
                    shimmerPhase = 1.25
                }
            }
        }
        .padding(16)
        .overlay {
            if running {
                AnimatedBorderBeam(cornerRadius: 22, color: ProspectraPalette.modernGreen)
            }
        }
        .liquidGlassCard(radius: 22)
    }

    // MARK: - Stats Strip

    private var statsStrip: some View {
        HStack(spacing: 10) {
            miniStat("Leads", value: cachedTotals.leads, color: .white)
            miniStat("Drafts", value: cachedTotals.drafts, color: ProspectraPalette.amber)
            miniStat("Active", value: cachedTotals.active, color: ProspectraPalette.emerald)
        }
    }

    private func recomputeTotals() {
        var leads = 0, drafts = 0, active = 0
        for c in campaigns {
            leads += c.leadCount
            drafts += (c.draftCount ?? 0)
            active += (c.approvedActiveCount ?? 0)
        }
        cachedTotals = (leads, drafts, active)
    }

    private func miniStat(_ label: String, value: Int, color: Color) -> some View {
        VStack(spacing: 3) {
            AnimatedCountText(
                value: value,
                font: .system(size: 20, weight: .bold, design: .rounded),
                color: color
            )
            Text(label.uppercased())
                .font(.system(size: 9.5, weight: .bold, design: .rounded))
                .tracking(1.0)
                .foregroundStyle(ProspectraPalette.textMuted)
        }
        .frame(maxWidth: .infinity)
        .designerCard(radius: 16, padding: 12)
    }

    // MARK: - Empty Card

    private var emptyCampaignsCard: some View {
        VStack(spacing: 14) {
            ZStack {
                Circle()
                    .fill(Color.white.opacity(0.08))
                    .frame(width: 68, height: 68)
                Image(systemName: "globe.americas.fill")
                    .font(.system(size: 28))
                    .foregroundStyle(.white)
            }
            Text("Launch Your First Campaign")
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
            Text("Pick any global city and niche for Websites, Mobile Apps, or Both — then generate verified leads & AI drafts with one tap.")
                .font(.system(size: 13))
                .foregroundStyle(ProspectraPalette.textSecondary)
                .multilineTextAlignment(.center)
            Button {
                Haptics.impact()
                showBuilder = true
            } label: {
                Label("Create Campaign", systemImage: "plus.circle.fill")
                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                    .foregroundStyle(Color.black)
                    .padding(.horizontal, 22)
                    .padding(.vertical, 12)
                    .background(Capsule().fill(Color.white))
                    .metallicShimmer()
            }
            .buttonStyle(TactileButtonStyle())
            .padding(.top, 4)
        }
        .frame(maxWidth: .infinity)
        .designerCard(radius: 24, padding: 26)
    }

    // MARK: - Recent Jobs Feed

    private var recentJobsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Recent Generation Jobs")
                .font(.system(size: 14.5, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            VStack(spacing: 0) {
                ForEach(Array(recentJobs.prefix(5).enumerated()), id: \.element.id) { idx, job in
                    HStack(spacing: 10) {
                        Circle()
                            .fill(
                                job.isFinished
                                    ? (job.isSuccess ? ProspectraPalette.emerald : ProspectraPalette.coral)
                                    : Color.white
                            )
                            .frame(width: 7, height: 7)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(job.title ?? job.stageLabel ?? "Pipeline Job")
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                            if let d = job.detail, !d.isEmpty {
                                Text(d)
                                    .font(.system(size: 11))
                                    .foregroundStyle(ProspectraPalette.textMuted)
                                    .lineLimit(1)
                            }
                        }
                        Spacer()
                        Text("\(job.percent)%")
                            .font(.system(size: 12, weight: .bold, design: .rounded))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                    }
                    .padding(.vertical, 9)
                    if idx < min(recentJobs.count, 5) - 1 {
                        Divider().background(Color.white.opacity(0.06))
                    }
                }
            }
            .designerCard(radius: 20, padding: 14)
        }
    }

    // MARK: - Helpers & Actions

    private func loadAll() async {
        isLoading = campaigns.isEmpty
        async let campsTask = api.fetchCampaigns()
        async let jobsTask = api.fetchRecentJobs(limit: 8)
        let shouldFetchPresets = (presets == nil && api.cachedPresets == nil)

        if shouldFetchPresets {
            Task {
                if let p = try? await api.fetchPresets() {
                    await MainActor.run { presets = p }
                }
            }
        } else if presets == nil {
            presets = api.cachedPresets
        }

        if let c = try? await campsTask {
            campaigns = c
            recomputeTotals()
        }
        if let j = try? await jobsTask {
            recentJobs = j
            if activeJob == nil, let running = j.first(where: { !$0.isFinished }) {
                activeJob = running
                pollJob(running.id)
            }
        }
        isLoading = false
    }

    private func launchPipeline(for camp: CampaignItem) {
        Haptics.impact()
        Task {
            do {
                let launched = try await api.startCampaignPipeline(
                    campaignId: camp.id,
                    discoverLimit: 25,
                    useCache: false
                )
                showToast("Pipeline started for \(camp.city)!")
                pollJob(launched.jobId)
            } catch {
                Haptics.error()
                showToast("Couldn't start: \(error.localizedDescription)")
            }
        }
    }

    private func launchStep(for camp: CampaignItem, step: String, label: String) {
        Haptics.impact()
        Task {
            do {
                let launched = try await api.startCampaignStep(campaignId: camp.id, step: step)
                showToast("\(label) running…")
                pollJob(launched.jobId)
            } catch {
                Haptics.error()
                showToast("Step error: \(error.localizedDescription)")
            }
        }
    }

    private func pollJob(_ jobId: String) {
        jobPollTask?.cancel()
        jobPollTask = Task {
            for _ in 0..<180 {
                if Task.isCancelled { break }
                if let status = try? await api.fetchJobStatus(jobId: jobId) {
                    await MainActor.run {
                        // Avoid wrapping full CampaignsView body in spring animation every tick
                        activeJob = status
                    }
                    if status.isFinished {
                        await MainActor.run {
                            if status.isSuccess {
                                Haptics.success()
                                burstTrigger += 1
                                showToast("Generation complete!")
                            } else {
                                Haptics.error()
                            }
                            onDataChanged?()
                        }
                        await loadAll()
                        break
                    }
                }
                try? await Task.sleep(nanoseconds: 1_600_000_000)
            }
        }
    }

    private func deleteCampaign(_ camp: CampaignItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            campaigns.removeAll { $0.id == camp.id }
            recomputeTotals()
        }
        api.cachedCampaigns = campaigns
        Task {
            do {
                try await api.deleteCampaign(id: camp.id, protectApproved: true)
                await loadAll()
                onDataChanged?()
                showToast("Deleted \(camp.city) safely")
            } catch {
                Haptics.error()
                showToast("Delete failed: \(error.localizedDescription)")
                await loadAll()
            }
        }
    }

    private func clearUnapproved() {
        Haptics.warning()
        Task {
            do {
                try await api.clearUnapprovedCampaigns()
                await loadAll()
                onDataChanged?()
                showToast("Cleared unapproved campaigns")
            } catch {
                Haptics.error()
                showToast("Clear failed: \(error.localizedDescription)")
                await loadAll()
            }
        }
    }

    private func showToast(_ text: String) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { toast = text }
        Task {
            try? await Task.sleep(nanoseconds: 2_200_000_000)
            withAnimation { toast = nil }
        }
    }
}

// MARK: - Equatable Campaign Row (Zero per-row shimmer / 3D transform / redundant re-renders)

private struct CampaignCardRow: View, Equatable {
    let camp: CampaignItem
    let isThisRunning: Bool
    let onRunPipeline: () -> Void
    let onRunStep: (String, String) -> Void
    let onDelete: () -> Void

    static func == (lhs: CampaignCardRow, rhs: CampaignCardRow) -> Bool {
        lhs.camp == rhs.camp && lhs.isThisRunning == rhs.isThisRunning
    }

    private static let appFriendlyKeys: Set<String> = [
        "dentist", "med_spa", "salon_spa", "clinic", "gym_fitness", "boutique_hotel", "restaurant", "real_estate", "auto_detailing", "wedding_events", "photography_studio"
    ]

    private static let stepDefs: [(String, String, String)] = [
        ("discover", "Discover", "magnifyingglass"),
        ("scan", "Audit", "globe.badge.chevron.backward"),
        ("enrich-reviews", "Reviews", "star.fill"),
        ("find-emails", "Emails", "at"),
        ("generate-drafts", "Drafts", "sparkles"),
    ]

    var body: some View {
        let appReady = Self.appFriendlyKeys.contains(camp.nicheKey.lowercased())
        let tzShort = camp.timezone.split(separator: "/").last.map(String.init) ?? camp.timezone

        VStack(alignment: .leading, spacing: 13) {
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(ProspectraPalette.surfaceHigh)
                        .frame(width: 44, height: 44)
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .strokeBorder(Color.white.opacity(0.14), lineWidth: 0.8)
                        )
                    Text(camp.countryCode.uppercased())
                        .font(.system(size: 12.5, weight: .black, design: .rounded))
                        .foregroundStyle(.white)
                }

                VStack(alignment: .leading, spacing: 3) {
                    Text(camp.name)
                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    HStack(spacing: 6) {
                        Text("\(camp.city) · \(camp.dailyCap)/day")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                        if appReady {
                            PillTag(text: "WEB + APP", color: .white)
                        }
                    }
                }

                Spacer()

                Button(action: onDelete) {
                    Image(systemName: "trash")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.coral.opacity(0.85))
                        .padding(8)
                        .background(Circle().fill(ProspectraPalette.coral.opacity(0.12)))
                }
                .buttonStyle(TactileButtonStyle())
            }

            HStack(spacing: 8) {
                PillTag(text: "\(camp.leadCount) leads", color: .white)
                if let d = camp.draftCount, d > 0 {
                    PillTag(text: "\(d) draft", color: ProspectraPalette.amber)
                }
                if let a = camp.approvedActiveCount, a > 0 {
                    PillTag(text: "\(a) active", color: ProspectraPalette.emerald)
                }
                Spacer()
                Text(tzShort)
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }

            Button(action: onRunPipeline) {
                HStack(spacing: 8) {
                    if isThisRunning {
                        OrbitalRadarRing(size: 16, color: .black)
                    } else {
                        Image(systemName: "play.fill")
                            .font(.system(size: 11.5, weight: .black))
                            .foregroundStyle(ProspectraPalette.modernGreenDeep)
                    }
                    Text(isThisRunning ? "Running Full Pipeline…" : "Run Full Pipeline (Generate All)")
                        .font(.system(size: 13, weight: .bold, design: .rounded))
                }
                .foregroundStyle(Color.black)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 11.5)
                .background(Capsule().fill(Color.white))
            }
            .buttonStyle(TactileButtonStyle())
            .disabled(isThisRunning)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 7) {
                    ForEach(Self.stepDefs, id: \.0) { stepKey, title, icon in
                        Button {
                            onRunStep(stepKey, title)
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: icon)
                                    .font(.system(size: 10.5, weight: .semibold))
                                Text(title)
                                    .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(.white.opacity(0.9))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7.5)
                            .background(
                                Capsule()
                                    .fill(ProspectraPalette.surfaceHigh)
                                    .overlay(Capsule().strokeBorder(Color.white.opacity(0.10), lineWidth: 0.7))
                            )
                        }
                        .buttonStyle(TactileButtonStyle(scale: 0.93))
                        .disabled(isThisRunning)
                    }
                }
            }
        }
        .designerCard(radius: 22, padding: 16)
    }
}

// MARK: - Animated New Campaign(s) Builder with Web / Mobile App Service Focus

private struct NewCampaignBuilderSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    let presets: PresetsResponse?
    let onCreated: ([CampaignItem], Bool) async -> Void

    @State private var serviceFocus = 0 // 0 = Web + Apps, 1 = Websites, 2 = Mobile Apps, 3 = Radars
    @State private var selectedStreams: Set<String> = ["new_company_registry"]
    @State private var cityQuery = ""
    @State private var selectedCities: Set<String> = ["us_austin"]
    @State private var selectedNiches: Set<String> = ["dentist"]
    @State private var dailyCap: Double = 15
    @State private var reviewMode = true
    @State private var isCreating = false
    @State private var localPresets: PresetsResponse?
    @Namespace private var focusNS

    private let focuses: [(Int, String, String)] = [
        (0, "Web + Apps", "sparkles"),
        (1, "Websites", "globe"),
        (2, "Apps", "iphone"),
        (3, "Radars", "antenna.radiowaves.left.and.right"),
    ]

    private var streamOptions: [StreamPresetItem] {
        if let sp = (presets ?? localPresets)?.streamPresets, !sp.isEmpty { return sp }
        return [
            StreamPresetItem(key: "new_company_registry", nicheKey: "new_companies", label: "Worldwide New Companies", subtitle: "Newly registered service businesses with no website yet.", bestChannel: "Email / IG / WhatsApp"),
            StreamPresetItem(key: "web3_builder", nicheKey: "web3_builders", label: "Web3 & Hackathon Builders", subtitle: "ETHGlobal / Devfolio / Linktree-only Web3 projects.", bestChannel: "X / Telegram / Discord"),
            StreamPresetItem(key: "linktree_brand", nicheKey: "linktree_brands", label: "Bio / Ads-to-Linktree Brands", subtitle: "High-ticket salons, med-spas & events on bio links.", bestChannel: "Instagram / WhatsApp DM"),
            StreamPresetItem(key: "indie_mvp", nicheKey: "indie_mvps", label: "Startup & Indie MVPs", subtitle: "Show HN & Indie Hackers launches needing polish/iOS apps.", bestChannel: "Founder DM / Email"),
        ]
    }

    private let appRecommendedKeys: Set<String> = [
        "dentist", "med_spa", "salon_spa", "clinic", "gym_fitness", "boutique_hotel", "restaurant", "real_estate", "auto_detailing", "wedding_events", "photography_studio"
    ]

    private var cities: [CityPresetItem] {
        let all = (presets ?? localPresets)?.cities ?? []
        let q = cityQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return Array(all.prefix(24)) }
        return all.filter {
            $0.city.lowercased().contains(q) ||
            $0.countryName.lowercased().contains(q) ||
            $0.countryCode.lowercased().contains(q)
        }
    }

    private var niches: [NichePresetItem] {
        let all = (presets ?? localPresets)?.niches ?? []
        if serviceFocus == 2 {
            return all.sorted {
                let aRec = appRecommendedKeys.contains($0.key) ? 0 : 1
                let bRec = appRecommendedKeys.contains($1.key) ? 0 : 1
                return aRec < bRec
            }
        }
        return all
    }

    private var totalCombinations: Int {
        serviceFocus == 3 ? selectedStreams.count : (selectedCities.count * selectedNiches.count)
    }

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 20) {
                        // Service Focus Selector (Web + Apps / Websites / Mobile Apps)
                        VStack(alignment: .leading, spacing: 9) {
                            sectionTitle("SERVICE FOCUS")
                            HStack(spacing: 4) {
                                ForEach(focuses, id: \.0) { idx, label, icon in
                                    let active = serviceFocus == idx
                                    Button {
                                        Haptics.tick()
                                        withAnimation(.spring(response: 0.32, dampingFraction: 0.76)) {
                                            serviceFocus = idx
                                        }
                                    } label: {
                                        HStack(spacing: 5) {
                                            Image(systemName: icon)
                                                .font(.system(size: 11, weight: .bold))
                                            Text(label)
                                                .font(.system(size: 12, weight: .semibold, design: .rounded))
                                        }
                                        .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 9)
                                        .background {
                                            if active {
                                                Capsule()
                                                    .fill(Color.white)
                                                    .matchedGeometryEffect(id: "svc_focus_pill", in: focusNS)
                                            }
                                        }
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .padding(4)
                            .background(Capsule().fill(ProspectraPalette.surfaceHigh))

                            Text(serviceHint)
                                .font(.system(size: 12))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }

                        if serviceFocus == 3 {
                            VStack(alignment: .leading, spacing: 10) {
                                sectionTitle("GLOBAL RADAR STREAMS (\(selectedStreams.count))")
                                ForEach(streamOptions) { st in
                                    let sel = selectedStreams.contains(st.key)
                                    Button {
                                        Haptics.tick()
                                        withAnimation(.spring(response: 0.25, dampingFraction: 0.78)) {
                                            if sel {
                                                if selectedStreams.count > 1 { selectedStreams.remove(st.key) }
                                            } else {
                                                selectedStreams.insert(st.key)
                                            }
                                        }
                                    } label: {
                                        HStack(alignment: .top, spacing: 10) {
                                            Image(systemName: sel ? "checkmark.circle.fill" : "circle")
                                                .font(.system(size: 18))
                                                .foregroundStyle(sel ? ProspectraPalette.emerald : ProspectraPalette.textMuted)
                                                .padding(.top, 2)
                                            VStack(alignment: .leading, spacing: 3) {
                                                Text(st.label)
                                                    .font(.system(size: 14, weight: .bold, design: .rounded))
                                                    .foregroundStyle(.white)
                                                Text(st.subtitle)
                                                    .font(.system(size: 12))
                                                    .foregroundStyle(ProspectraPalette.textSecondary)
                                                    .multilineTextAlignment(.leading)
                                                Text("Best channel: \(st.bestChannel)")
                                                    .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                                    .foregroundStyle(ProspectraPalette.emerald)
                                            }
                                            Spacer()
                                        }
                                        .padding(12)
                                        .background(
                                            RoundedRectangle(cornerRadius: 15, style: .continuous)
                                                .fill(sel ? ProspectraPalette.surfaceHigh : ProspectraPalette.surface)
                                                .overlay(
                                                    RoundedRectangle(cornerRadius: 15, style: .continuous)
                                                        .strokeBorder(sel ? ProspectraPalette.emerald.opacity(0.6) : Color.white.opacity(0.08), lineWidth: 1)
                                                )
                                        )
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        } else {
                        // Target Global Cities
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                sectionTitle("TARGET CITIES (\(selectedCities.count))")
                                Spacer()
                                Text("Multi-select")
                                    .font(.system(size: 11))
                                    .foregroundStyle(ProspectraPalette.textMuted)
                            }

                            HStack(spacing: 8) {
                                Image(systemName: "magnifyingglass")
                                    .foregroundStyle(ProspectraPalette.textMuted)
                                TextField("Filter city or country (Dubai, China, UK…)", text: $cityQuery)
                                    .font(.system(size: 13.5))
                                    .foregroundStyle(.white)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 10)
                            .background(
                                RoundedRectangle(cornerRadius: 14, style: .continuous)
                                    .fill(ProspectraPalette.surfaceHigh)
                            )

                            LazyVGrid(columns: [GridItem(.adaptive(minimum: 112), spacing: 8)], spacing: 8) {
                                ForEach(cities) { city in
                                    let sel = selectedCities.contains(city.key)
                                    Button {
                                        Haptics.tick()
                                        withAnimation(.spring(response: 0.25, dampingFraction: 0.72)) {
                                            if sel {
                                                if selectedCities.count > 1 { selectedCities.remove(city.key) }
                                            } else {
                                                selectedCities.insert(city.key)
                                            }
                                        }
                                    } label: {
                                        HStack(spacing: 5) {
                                            if sel {
                                                Image(systemName: "checkmark")
                                                    .font(.system(size: 9.5, weight: .black))
                                            }
                                            Text("\(city.city), \(city.countryCode)")
                                                .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                                                .lineLimit(1)
                                        }
                                        .foregroundStyle(sel ? Color.black : .white)
                                        .frame(maxWidth: .infinity)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 9)
                                        .background(
                                            Capsule()
                                                .fill(sel ? Color.white : ProspectraPalette.surface)
                                                .overlay(
                                                    Capsule()
                                                        .strokeBorder(Color.white.opacity(sel ? 0 : 0.10), lineWidth: 0.8)
                                                )
                                        )
                                    }
                                    .buttonStyle(TactileButtonStyle(scale: 0.94))
                                }
                            }
                        }

                        // Target Niches
                        VStack(alignment: .leading, spacing: 10) {
                            sectionTitle("HIGH-TICKET NICHES (\(selectedNiches.count))")

                            LazyVGrid(columns: [GridItem(.adaptive(minimum: 146), spacing: 8)], spacing: 8) {
                                ForEach(niches) { niche in
                                    let sel = selectedNiches.contains(niche.key)
                                    let isAppFit = appRecommendedKeys.contains(niche.key)
                                    Button {
                                        Haptics.tick()
                                        withAnimation(.spring(response: 0.25, dampingFraction: 0.72)) {
                                            if sel {
                                                if selectedNiches.count > 1 { selectedNiches.remove(niche.key) }
                                            } else {
                                                selectedNiches.insert(niche.key)
                                            }
                                        }
                                    } label: {
                                        VStack(alignment: .leading, spacing: 2) {
                                            HStack(spacing: 4) {
                                                if sel {
                                                    Image(systemName: "checkmark.circle.fill")
                                                        .font(.system(size: 11))
                                                }
                                                Text(niche.label)
                                                    .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                                                    .lineLimit(1)
                                            }
                                            if isAppFit && serviceFocus != 1 {
                                                Text("APP + WEB FIT")
                                                    .font(.system(size: 8.5, weight: .bold, design: .rounded))
                                                    .tracking(0.6)
                                                    .opacity(sel ? 0.65 : 0.45)
                                            }
                                        }
                                        .foregroundStyle(sel ? Color.black : .white)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 10)
                                        .background(
                                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                                .fill(sel ? Color.white : ProspectraPalette.surface)
                                                .overlay(
                                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                                        .strokeBorder(Color.white.opacity(sel ? 0 : 0.10), lineWidth: 0.8)
                                                )
                                        )
                                    }
                                    .buttonStyle(TactileButtonStyle(scale: 0.95))
                                }
                            }
                        }
                        }

                        // Daily Cap & Review Gate
                        VStack(spacing: 14) {
                            HStack {
                                Text("Daily Send Cap")
                                    .font(.system(size: 13.5, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                Text("\(Int(dailyCap))/day")
                                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .contentTransition(.numericText())
                            }
                            Slider(value: $dailyCap, in: 5...30, step: 1)
                                .tint(.white)

                            Divider().background(Color.white.opacity(0.08))

                            Toggle(isOn: $reviewMode) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Review Gate ON")
                                        .font(.system(size: 13.5, weight: .semibold))
                                        .foregroundStyle(.white)
                                    Text("Hold drafts in Queue before sending")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                }
                            }
                            .tint(ProspectraPalette.emerald)
                        }
                        .designerCard(radius: 20, padding: 16)

                        // Launch Actions
                        VStack(spacing: 10) {
                            Button {
                                createCampaigns(launchNow: true)
                            } label: {
                                HStack(spacing: 8) {
                                    if isCreating {
                                        ProgressView().tint(.black)
                                    } else {
                                        Image(systemName: "bolt.fill")
                                            .font(.system(size: 13, weight: .bold))
                                    }
                                    Text("Create & Generate Now (\(totalCombinations))")
                                        .font(.system(size: 14.5, weight: .bold, design: .rounded))
                                }
                                .foregroundStyle(Color.black)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 14.5)
                                .background(Capsule().fill(Color.white))
                                .metallicShimmer()
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(isCreating || totalCombinations == 0)

                            Button {
                                createCampaigns(launchNow: false)
                            } label: {
                                Text("Save Campaign(s) Only")
                                    .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .liquidGlassCapsule(interactive: true)
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(isCreating || totalCombinations == 0)
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 8)
                    .padding(.bottom, 36)
                }
            }
            .navigationTitle("New Campaign")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
            }
        }
        .task {
            if presets == nil {
                localPresets = try? await api.fetchPresets()
            }
        }
    }

    private var serviceHint: String {
        switch serviceFocus {
        case 1: return "Targets businesses with no site, broken/SSL-dead links, or weak mobile websites."
        case 2: return "Prioritizes 4.0★+ repeat-client businesses ideal for branded iOS & Android booking apps."
        case 3: return "Launch dedicated global campaigns for New Companies, Web3 Builders, Linktree/Bio Brands & Startup MVPs."
        default: return "Smart dual-lane: pitches websites where broken/missing, and branded mobile apps to established 4.0★+ businesses."
        }
    }

    private func sectionTitle(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 10.5, weight: .bold, design: .rounded))
            .tracking(1.3)
            .foregroundStyle(ProspectraPalette.textMuted)
    }

    private func createCampaigns(launchNow: Bool) {
        Haptics.impact()
        isCreating = true
        Task {
            var created: [CampaignItem] = []
            if serviceFocus == 3 {
                for stKey in selectedStreams.sorted() {
                    let meta = streamOptions.first { $0.key == stKey }
                    if let item = try? await api.createCampaign(
                        cityPresetKey: nil,
                        nicheKey: meta?.nicheKey ?? stKey,
                        sources: [stKey],
                        dailyCap: Int(dailyCap),
                        reviewMode: reviewMode,
                        customName: meta.map { "Global — \($0.label)" }
                    ) {
                        created.append(item)
                    }
                }
            } else {
                for cityKey in selectedCities.sorted() {
                    for nicheKey in selectedNiches.sorted() {
                        if let item = try? await api.createCampaign(
                            cityPresetKey: cityKey,
                            nicheKey: nicheKey,
                            dailyCap: Int(dailyCap),
                            reviewMode: reviewMode
                        ) {
                            created.append(item)
                        }
                    }
                }
            }
            isCreating = false
            await onCreated(created, launchNow)
        }
    }
}
