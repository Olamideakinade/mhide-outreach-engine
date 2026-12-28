import SwiftUI
import Charts

private struct FunnelChartPoint: Identifiable {
    let id = UUID()
    let stage: String
    let value: Int
    let color: Color
}

struct OverviewView: View {
    @EnvironmentObject var api: APIClient
    @Binding var selectedTab: Int
    @Binding var telemetryRoute: TelemetryRoute?
    @Binding var queueBadge: Int
    @Binding var inboxBadge: Int

    @State private var overview: OverviewResponse?
    @State private var isLoading = true
    @State private var isRunningAction = false
    @State private var isSyncingInbox = false
    @State private var chartMode: Int = 0 // 0 = Curve, 1 = Bars
    @State private var chartRevealed = false
    @State private var progressAnimated: Double = 0
    @State private var heroTilt = false
    @State private var burstTrigger = 0
    @State private var toastMessage: String?
    @State private var nowTick = Date()
    @State private var showMissionHub = false
    @Namespace private var chartNS
    @Environment(\.scenePhase) private var scenePhase

    private let liveSyncTimer = Timer.publish(every: 15, on: .main, in: .common).autoconnect()
    private let clockTimer = Timer.publish(every: 5, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(spacing: 20) {
                        topBrandHeader

                        // Live Global Markets & Radar Marquee Ticker
                        LiveMarketsTicker(items: [
                            "SHANGHAI CN · ACTIVE",
                            "BERLIN DE · ACTIVE",
                            "MADRID ES · ACTIVE",
                            "DUBAI UAE · ACTIVE",
                            "TOKYO JP · ACTIVE",
                            "LIVE BUYER RADAR ON",
                            "ZERO-CAP WHATSAPP READY"
                        ])
                        .staggerEntrance(index: 0)

                        if let ov = overview {
                            // 1. Revolut Metal / Apple Card Hero Pass with Sheen, Ring Gauge & 3D Lift
                            heroWalletCard(ov)
                                .staggerEntrance(index: 0)

                            // 2. 24/7 Active Client-Hunting & After-Cap Hustle Card
                            afterCapHustleCard(ov)
                                .staggerEntrance(index: 1)

                            // 3. Interactive Apple Stocks / Revolut Analytics Chart
                            analyticsChartCard(ov)
                                .staggerEntrance(index: 2)

                            // 4. Clean 2x2 Bento KPI Grid
                            bentoKPIGrid(ov)
                                .staggerEntrance(index: 3)

                            // 5. Clickable Verification Telemetry
                            if let acc = ov.accuracyMetrics {
                                telemetrySection(acc)
                                    .staggerEntrance(index: 4)
                            }

                            // 6. Recent Activity Feed
                            if let logs = ov.recentLogs, !logs.isEmpty {
                                activityFeedSection(Array(logs.prefix(6)))
                                    .staggerEntrance(index: 5)
                            }
                        } else if isLoading {
                            ShimmerCard(height: 196)
                            ShimmerCard(height: 220)
                            HStack(spacing: 12) {
                                ShimmerCard(height: 98)
                                ShimmerCard(height: 98)
                            }
                        } else {
                            emptyErrorCard
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 10)
                    .padding(.bottom, 104)
                }
                .refreshable {
                    Haptics.tap()
                    await loadOverview()
                }

                // Celebration sparkle burst when triggering autopilot
                SparkleBurstOverlay(trigger: burstTrigger)
            }
            .navigationBarHidden(true)
            .overlay(alignment: .top) {
                if let toastMessage {
                    toastBanner(toastMessage)
                        .transition(.move(edge: .top).combined(with: .opacity))
                        .padding(.top, 8)
                }
            }
        }
        .task { await loadOverview() }
        .onReceive(liveSyncTimer) { _ in
            guard scenePhase == .active else { return }
            Task { await loadOverview(silent: true) }
        }
        .onReceive(clockTimer) { t in
            nowTick = t
        }
        .onChange(of: scenePhase) { _, newPhase in
            if newPhase == .active {
                Task { await loadOverview(silent: true) }
            }
        }
        .sheet(isPresented: $showMissionHub) {
            MissionRadarHubSheet()
        }
    }

    private var syncedAgoLabel: String {
        guard let ts = api.lastSyncedAt else { return "SYNCING" }
        let sec = max(0, Int(nowTick.timeIntervalSince(ts)))
        if sec < 4 { return "LIVE NOW" }
        if sec < 60 { return "SYNCED \(sec)S AGO" }
        return "SYNCED \(sec / 60)M AGO"
    }

    // MARK: - Top Brand Header

    private var topBrandHeader: some View {
        HStack(spacing: 12) {
            BrandLogoView(size: 38)

            VStack(alignment: .leading, spacing: 2) {
                Text("PROSPECTRA")
                    .font(.system(size: 16, weight: .bold, design: .rounded))
                    .tracking(1.4)
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text("BY MHIDE")
                    .font(.system(size: 10, weight: .semibold, design: .rounded))
                    .tracking(1.8)
                    .foregroundStyle(ProspectraPalette.textSecondary)
            }

            Spacer()

            if let ov = overview {
                HStack(spacing: 7) {
                    if api.isLiveSyncing {
                        OrbitalRadarRing(size: 13, color: ProspectraPalette.ice)
                    } else {
                        LivePulseDot(
                            color: ov.status.globalPause ? ProspectraPalette.amber : ProspectraPalette.emerald,
                            size: 7
                        )
                    }
                    Text(ov.status.globalPause ? "PAUSED" : syncedAgoLabel)
                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                        .tracking(0.7)
                        .foregroundStyle(ProspectraPalette.textPrimary)
                }
                .padding(.horizontal, 11)
                .padding(.vertical, 6)
                .background(
                    Capsule()
                        .fill(ProspectraPalette.surface)
                        .overlay(
                            Capsule()
                                .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 1)
                        )
                )
            }
        }
        .padding(.top, 4)
    }

    // MARK: - Revolut Metal / Apple Card Hero Pass

    private func heroWalletCard(_ ov: OverviewResponse) -> some View {
        let cap = max(ov.status.dailyCap, 1)
        let sent = ov.status.sentToday
        let targetProgress = min(Double(sent) / Double(cap), 1.0)

        return ZStack {
            // Luxury silk cobalt mesh backdrop
            Image("HeroAurora")
                .resizable()
                .scaledToFill()
                .opacity(0.58)
                .overlay(
                    LinearGradient(
                        colors: [
                            Color(red: 0.05, green: 0.07, blue: 0.12).opacity(0.74),
                            Color(red: 0.06, green: 0.09, blue: 0.18).opacity(0.32)
                        ],
                        startPoint: .bottomLeading,
                        endPoint: .topTrailing
                    )
                )

            // Animated Metallic Sheen sweep across the pass
            MetallicSheenOverlay()

            VStack(alignment: .leading, spacing: 18) {
                HStack {
                    HStack(spacing: 7) {
                        if ov.autopilot.enabled {
                            LiveWaveformBars(color: ProspectraPalette.ice, height: 11)
                        } else {
                            Image(systemName: "pause.circle.fill")
                                .font(.system(size: 11, weight: .bold))
                                .foregroundStyle(ProspectraPalette.amber)
                        }
                        Text(ov.autopilot.enabled ? "AUTOPILOT ACTIVE" : "MANUAL STANDBY")
                            .font(.system(size: 10.5, weight: .bold, design: .rounded))
                            .tracking(1.1)
                            .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.95))
                    }
                    .padding(.horizontal, 11)
                    .padding(.vertical, 5.5)
                    .background(
                        Capsule()
                            .fill(Color.black.opacity(0.38))
                            .overlay(Capsule().strokeBorder(ProspectraPalette.ice.opacity(0.3), lineWidth: 0.8))
                    )

                    Spacer()

                    Text(ov.status.senderEmail)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.72))
                        .lineLimit(1)
                }

                // Giant Revolut-style Balance Readout + Animated Circular Ring Gauge
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 5) {
                            Text("\(sent)")
                                .font(.system(size: 50, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                                .contentTransition(.numericText())
                            Text("/ \(cap)")
                                .font(.system(size: 19, weight: .semibold, design: .rounded))
                                .foregroundStyle(Color.white.opacity(0.55))
                        }
                        Text("\(ov.funnel.sentTotal) TOTAL SENT ALL-TIME")
                            .font(.system(size: 9.5, weight: .bold, design: .rounded))
                            .tracking(1.1)
                            .foregroundStyle(Color.white.opacity(0.62))
                    }
                    Spacer()
                    AnimatedRingGauge(
                        progress: targetProgress,
                        size: 58,
                        lineWidth: 5.5,
                        accent: sent >= cap ? ProspectraPalette.emerald : ProspectraPalette.ice
                    )
                }

                // Animated illuminated progress bar with glowing tip
                GeometryReader { geo in
                    let fillW = max(10, geo.size.width * progressAnimated)
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(Color.white.opacity(0.14))
                        Capsule()
                            .fill(ProspectraPalette.brandGradient)
                            .frame(width: fillW)
                            .overlay(alignment: .trailing) {
                                Circle()
                                    .fill(.white)
                                    .frame(width: 6, height: 6)
                                    .shadow(color: ProspectraPalette.ice, radius: 5)
                            }
                    }
                }
                .frame(height: 6)
                .onAppear {
                    withAnimation(.spring(response: 0.9, dampingFraction: 0.78).delay(0.15)) {
                        progressAnimated = targetProgress
                    }
                }
                .onChange(of: targetProgress) { _, newVal in
                    withAnimation(.spring(response: 0.7, dampingFraction: 0.8)) {
                        progressAnimated = newVal
                    }
                }

                // Crisp Action Buttons with Symbol Effects
                HStack(spacing: 10) {
                    Button {
                        runQuickAction("Autopilot cycle triggered", celebrate: true) {
                            try await api.runAutopilotNow()
                        }
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "bolt.fill")
                                .font(.system(size: 12, weight: .bold))
                                .symbolEffect(.bounce, value: burstTrigger)
                            Text(isRunningAction ? "Running…" : "Run Cycle")
                                .font(.system(size: 13, weight: .semibold, design: .rounded))
                        }
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 11)
                        .background(
                            Capsule()
                                .fill(ProspectraPalette.cobalt)
                                .shadow(color: ProspectraPalette.cobalt.opacity(0.42), radius: 10, x: 0, y: 5)
                        )
                    }
                    .buttonStyle(TactileButtonStyle())
                    .disabled(isRunningAction)

                    Button {
                        syncInboxAction()
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "arrow.triangle.2.circlepath")
                                .font(.system(size: 12, weight: .semibold))
                                .rotationEffect(.degrees(isSyncingInbox ? 360 : 0))
                                .animation(
                                    isSyncingInbox
                                        ? .linear(duration: 0.9).repeatForever(autoreverses: false)
                                        : .default,
                                    value: isSyncingInbox
                                )
                            Text(isSyncingInbox ? "Syncing…" : "Sync Inbox")
                                .font(.system(size: 13, weight: .semibold, design: .rounded))
                        }
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 11)
                        .background(
                            Capsule()
                                .fill(Color.white.opacity(0.12))
                                .overlay(
                                    Capsule().strokeBorder(Color.white.opacity(0.18), lineWidth: 1)
                                )
                        )
                    }
                    .buttonStyle(TactileButtonStyle())
                    .disabled(isSyncingInbox)
                }
            }
            .padding(20)
        }
        .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
        .overlay(OrbitingRimGlow(cornerRadius: 26, lineWidth: 1.7))
        .shadow(color: ProspectraPalette.cobalt.opacity(heroTilt ? 0.34 : 0.22), radius: 24, x: 0, y: 12)
        .rotation3DEffect(.degrees(heroTilt ? 2.5 : 0), axis: (x: 1, y: -0.6, z: 0))
        .onTapGesture {
            Haptics.tap()
            withAnimation(.spring(response: 0.35, dampingFraction: 0.6)) { heroTilt = true }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                withAnimation(.spring(response: 0.45, dampingFraction: 0.7)) { heroTilt = false }
            }
        }
    }

    // MARK: - 24/7 Active Client-Hunting & After-Cap Hustle Card

    private func afterCapHustleCard(_ ov: OverviewResponse) -> some View {
        let capReached = ov.status.dailyCap > 0 && ov.status.sentToday >= ov.status.dailyCap

        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                ZStack {
                    OrbitalRadarRing(
                        size: 40,
                        color: capReached ? ProspectraPalette.emerald : ProspectraPalette.ice
                    )
                    Image(systemName: capReached ? "bolt.shield.fill" : "antenna.radiowaves.left.and.right")
                        .font(.system(size: 14, weight: .bold))
                        .foregroundStyle(capReached ? ProspectraPalette.emerald : ProspectraPalette.ice)
                }

                VStack(alignment: .leading, spacing: 3) {
                    Text(capReached ? "After-Cap Hunting Mode" : "24/7 Autonomous Engine")
                        .font(.system(size: 14.5, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                    Text(
                        capReached
                            ? "Email cap hit — now verifying WhatsApp numbers, enriching hot leads & staging tomorrow's 8:30 AM wave."
                            : "Live cloud sync every 15s · Auto-discovering, auditing websites & hunting WhatsApp + email clients."
                    )
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .lineLimit(2)
                }
            }

            // 1-Tap Zero-Cap Mission & Live Buyer Radar Hub!
            Button {
                Haptics.impact()
                showMissionHub = true
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "scope")
                        .font(.system(size: 13, weight: .bold))
                    Text("Open Live Hiring Radar & Zero-Cap Mission")
                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                    Spacer()
                    Image(systemName: "arrow.right")
                        .font(.system(size: 11.5, weight: .bold))
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 14)
                .padding(.vertical, 11)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(ProspectraPalette.brandGradient)
                        .shadow(color: ProspectraPalette.cobalt.opacity(0.35), radius: 10, x: 0, y: 5)
                )
            }
            .buttonStyle(TactileButtonStyle())
        }
        .designerCard(radius: 22, padding: 16, accent: capReached ? ProspectraPalette.emerald : ProspectraPalette.cobalt)
    }

    // MARK: - Interactive Swift Charts Analytics Card with Animated Reveal

    private func analyticsChartCard(_ ov: OverviewResponse) -> some View {
        let points: [FunnelChartPoint] = [
            .init(stage: "Found",   value: chartRevealed ? ov.funnel.found : 0,          color: ProspectraPalette.ice),
            .init(stage: "Hot",     value: chartRevealed ? ov.funnel.hot : 0,            color: ProspectraPalette.coral),
            .init(stage: "Emails",  value: chartRevealed ? ov.funnel.verifiedEmails : 0, color: ProspectraPalette.cobalt),
            .init(stage: "Queue",   value: chartRevealed ? ov.funnel.draftsWaiting : 0,  color: ProspectraPalette.amber),
            .init(stage: "Sent",    value: chartRevealed ? ov.funnel.sentTotal : 0,      color: ProspectraPalette.emerald),
            .init(stage: "Replies", value: chartRevealed ? ov.funnel.replied : 0,        color: Color.white),
        ]

        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Pipeline Analytics")
                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                    Text("\(ov.funnel.campaigns) active campaign(s)")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }

                Spacer()

                // Sliding Curve / Bars pill switch
                HStack(spacing: 3) {
                    chartTogglePill("Curve", active: chartMode == 0) {
                        Haptics.tap()
                        withAnimation(.spring(response: 0.34, dampingFraction: 0.74)) { chartMode = 0 }
                    }
                    chartTogglePill("Bars", active: chartMode == 1) {
                        Haptics.tap()
                        withAnimation(.spring(response: 0.34, dampingFraction: 0.74)) { chartMode = 1 }
                    }
                }
                .padding(3)
                .background(Capsule().fill(ProspectraPalette.surfaceHigh))
            }

            Chart(points) { pt in
                if chartMode == 0 {
                    AreaMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .interpolationMethod(.catmullRom)
                    .foregroundStyle(
                        LinearGradient(
                            colors: [ProspectraPalette.cobalt.opacity(0.44), ProspectraPalette.cobalt.opacity(0.01)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )

                    LineMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .interpolationMethod(.catmullRom)
                    .lineStyle(StrokeStyle(lineWidth: 2.6, lineCap: .round))
                    .foregroundStyle(ProspectraPalette.brandGradient)

                    PointMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .symbolSize(42)
                    .foregroundStyle(.white)
                } else {
                    BarMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .cornerRadius(7)
                    .foregroundStyle(
                        LinearGradient(
                            colors: [pt.color, pt.color.opacity(0.45)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                }
            }
            .animation(.spring(response: 0.65, dampingFraction: 0.78), value: chartRevealed)
            .animation(.spring(response: 0.42, dampingFraction: 0.8), value: chartMode)
            .chartYAxis {
                AxisMarks(position: .leading) { _ in
                    AxisGridLine(stroke: StrokeStyle(lineWidth: 0.6, dash: [3, 4]))
                        .foregroundStyle(Color.white.opacity(0.08))
                    AxisValueLabel()
                        .font(.system(size: 10, weight: .medium, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textMuted)
                }
            }
            .chartXAxis {
                AxisMarks { _ in
                    AxisValueLabel()
                        .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }
            }
            .frame(height: 165)
            .onAppear {
                guard !chartRevealed else { return }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.14) {
                    withAnimation(.spring(response: 0.72, dampingFraction: 0.78)) {
                        chartRevealed = true
                    }
                }
            }
        }
        .designerCard(radius: 24, padding: 18)
    }

    private func chartTogglePill(_ title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(active ? .white : ProspectraPalette.textSecondary)
                .padding(.horizontal, 11)
                .padding(.vertical, 5)
                .background {
                    if active {
                        Capsule()
                            .fill(ProspectraPalette.cobalt)
                            .matchedGeometryEffect(id: "chart_mode_pill", in: chartNS)
                    }
                }
        }
        .buttonStyle(.plain)
    }

    // MARK: - 2x2 Bento KPI Grid

    private func bentoKPIGrid(_ ov: OverviewResponse) -> some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
            bentoTile(
                title: "Hot Opportunities",
                value: ov.funnel.hot,
                subtitle: "\(ov.funnel.warm) warm",
                icon: "flame.fill",
                color: ProspectraPalette.coral
            ) {
                Haptics.tap()
                telemetryRoute = TelemetryRoute(key: "qual_hot", title: "Hot Opportunities")
                selectedTab = 2
            }

            bentoTile(
                title: "Verified Emails",
                value: ov.funnel.verifiedEmails,
                subtitle: "\(ov.funnel.found) discovered",
                icon: "checkmark.seal.fill",
                color: ProspectraPalette.cobalt
            ) {
                Haptics.tap()
                telemetryRoute = TelemetryRoute(key: "verified_public_emails", title: "Verified Emails")
                selectedTab = 2
            }

            bentoTile(
                title: "Approval Queue",
                value: ov.funnel.draftsWaiting,
                subtitle: "\(ov.funnel.approvedActive) active",
                icon: "rectangle.stack.fill",
                color: ProspectraPalette.amber
            ) {
                Haptics.tap()
                selectedTab = 1
            }

            bentoTile(
                title: "Replies & Wins",
                value: ov.funnel.replied,
                subtitle: "\(ov.funnel.won) won deal(s)",
                icon: "bubble.left.and.bubble.right.fill",
                color: ProspectraPalette.emerald
            ) {
                Haptics.tap()
                selectedTab = 3
            }
        }
    }

    private func bentoTile(
        title: String,
        value: Int,
        subtitle: String,
        icon: String,
        color: Color,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    ZStack {
                        Circle()
                            .fill(color.opacity(0.16))
                            .frame(width: 32, height: 32)
                        Image(systemName: icon)
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(color)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.textMuted)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text("\(value)")
                        .font(.system(size: 28, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .contentTransition(.numericText())
                    Text(title)
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(1)
                    Text(subtitle)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textMuted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RadialGradient(
                    colors: [color.opacity(0.14), .clear],
                    center: .topLeading,
                    startRadius: 2,
                    endRadius: 95
                )
            )
            .designerCard(radius: 20, padding: 15, accent: color)
        }
        .buttonStyle(TactileButtonStyle())
    }

    // MARK: - Verification Telemetry Strip

    private func telemetrySection(_ acc: AccuracyMetrics) -> some View {
        let items: [(String, String, Int, Color)] = [
            ("verified_businesses",     "Verified Biz",  acc.verifiedBusinesses,    ProspectraPalette.emerald),
            ("sites_no_website",        "No Website",    acc.sitesNoWebsite,        ProspectraPalette.amber),
            ("sites_working",           "Sites Live",    acc.sitesWorking,          ProspectraPalette.ice),
            ("sites_confirmed_offline", "Offline Sites", acc.sitesConfirmedOffline, ProspectraPalette.coral),
            ("verified_public_emails",  "Public Emails", acc.verifiedPublicEmails,  ProspectraPalette.cobalt),
            ("qual_needs_review",       "Needs Review",  acc.qualNeedsReview,       ProspectraPalette.textSecondary),
        ]

        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Verification Telemetry")
                    .font(.system(size: 15.5, weight: .bold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Spacer()
                Text("Tap to filter")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }

            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
                ForEach(items, id: \.0) { item in
                    Button {
                        Haptics.tap()
                        telemetryRoute = TelemetryRoute(key: item.0, title: item.1)
                        selectedTab = 2
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Circle().fill(item.3).frame(width: 6, height: 6)
                                Spacer()
                            }
                            Text("\(item.2)")
                                .font(.system(size: 20, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                                .contentTransition(.numericText())
                            Text(item.1)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .lineLimit(1)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .designerCard(radius: 16, padding: 12)
                    }
                    .buttonStyle(TactileButtonStyle())
                }
            }
        }
    }

    // MARK: - Activity Feed

    private func activityFeedSection(_ logs: [ActivityLogItem]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Recent Activity")
                .font(.system(size: 15.5, weight: .bold, design: .rounded))
                .foregroundStyle(ProspectraPalette.textPrimary)

            VStack(spacing: 0) {
                ForEach(Array(logs.enumerated()), id: \.element.id) { idx, log in
                    HStack(spacing: 12) {
                        ZStack {
                            Circle()
                                .fill(ProspectraPalette.cobalt.opacity(0.14))
                                .frame(width: 34, height: 34)
                            Image(systemName: iconForEvent(log.eventType))
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.ice)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            Text(log.eventType.replacingOccurrences(of: "_", with: " ").capitalized)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            if let detail = log.detail, !detail.isEmpty {
                                Text(detail)
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                                    .lineLimit(1)
                            }
                        }

                        Spacer()
                    }
                    .padding(.vertical, 10)

                    if idx < logs.count - 1 {
                        Divider().background(Color.white.opacity(0.06))
                    }
                }
            }
            .designerCard(radius: 22, padding: 14)
        }
    }

    private func iconForEvent(_ type: String) -> String {
        let lower = type.lowercased()
        if lower.contains("sent") || lower.contains("email") { return "paperplane.fill" }
        if lower.contains("reply") || lower.contains("inbox") { return "envelope.open.fill" }
        if lower.contains("autopilot") { return "sparkles" }
        return "waveform.path.ecg"
    }

    private var emptyErrorCard: some View {
        VStack(spacing: 12) {
            Image(systemName: "wifi.slash")
                .font(.system(size: 28))
                .foregroundStyle(ProspectraPalette.textMuted)
            Text("Couldn't reach engine")
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(ProspectraPalette.textPrimary)
            Button("Retry") {
                Task { await loadOverview() }
            }
            .font(.system(size: 13.5, weight: .semibold))
            .foregroundStyle(.white)
            .padding(.horizontal, 20)
            .padding(.vertical, 9)
            .background(Capsule().fill(ProspectraPalette.cobalt))
        }
        .frame(maxWidth: .infinity)
        .designerCard(radius: 24, padding: 28)
    }

    private func toastBanner(_ text: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(ProspectraPalette.emerald)
            Text(text)
                .font(.system(size: 13, weight: .semibold, design: .rounded))
                .foregroundStyle(.white)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(
            Capsule()
                .fill(ProspectraPalette.surfaceHigh)
                .overlay(Capsule().strokeBorder(ProspectraPalette.emerald.opacity(0.45), lineWidth: 1))
                .shadow(color: .black.opacity(0.45), radius: 14, x: 0, y: 6)
        )
    }

    private func loadOverview(silent: Bool = false) async {
        if !silent {
            isLoading = overview == nil
        }
        do {
            let ov = try await api.fetchOverview()
            withAnimation(.spring(response: 0.4, dampingFraction: 0.82)) {
                self.overview = ov
                self.queueBadge = ov.funnel.draftsWaiting
                self.inboxBadge = ov.funnel.replied
            }
            NotificationManager.shared.processOverviewDelta(ov)
        } catch {
            // keep existing data
        }
        if !silent {
            isLoading = false
        }
    }

    private func runQuickAction(_ message: String, celebrate: Bool = false, work: @escaping () async throws -> Void) {
        Haptics.impact()
        isRunningAction = true
        Task {
            do {
                try await work()
                Haptics.success()
                if celebrate { burstTrigger += 1 }
                await loadOverview()
                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                    toastMessage = message
                }
                try? await Task.sleep(nanoseconds: 2_200_000_000)
                withAnimation { toastMessage = nil }
            } catch {
                Haptics.error()
            }
            isRunningAction = false
        }
    }

    private func syncInboxAction() {
        Haptics.impact()
        isSyncingInbox = true
        Task {
            do {
                try await api.pollInboxNow()
                Haptics.success()
                await loadOverview()
                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                    toastMessage = "Inbox synced"
                }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                withAnimation { toastMessage = nil }
            } catch {
                Haptics.error()
            }
            isSyncingInbox = false
        }
    }
}

// MARK: - Live Hiring Radar & Zero-Cap Multi-Channel Mission Hub Sheet

private struct MissionRadarHubSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    @Environment(\.openURL) var openURL

    @State private var mission: DailyMissionResponse?
    @State private var tab = 0 // 0 = Hiring Radar, 1 = WhatsApp Blitz, 2 = Social & Follow-Up
    @State private var isLoading = true
    @State private var isScanning = false
    @State private var toast: String?
    @Namespace private var missionNS

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Sliding 3-Tab Pill Bar
                    HStack(spacing: 4) {
                        segPill("Hiring Radar", count: mission?.radarOpportunities.count ?? 0, idx: 0)
                        segPill("WhatsApp", count: mission?.whatsappReady.count ?? 0, idx: 1)
                        segPill("DM / Form", count: (mission?.socialAndForm.count ?? 0) + (mission?.followupEscalations.count ?? 0), idx: 2)
                    }
                    .padding(4)
                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                    .padding(.horizontal, 18)

                    if isLoading && mission == nil {
                        VStack(spacing: 12) {
                            ShimmerCard(height: 120)
                            ShimmerCard(height: 120)
                        }
                        .padding(.horizontal, 18)
                        Spacer()
                    } else if let m = mission {
                        ScrollView(showsIndicators: false) {
                            LazyVStack(spacing: 12) {
                                if tab == 0 {
                                    radarList(m.radarOpportunities)
                                } else if tab == 1 {
                                    whatsappList(m.whatsappReady)
                                } else {
                                    socialAndFollowupList(m.followupEscalations + m.socialAndForm)
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, 32)
                        }
                    }
                }
                .padding(.top, 10)
            }
            .navigationTitle("Zero-Cap Client Mission")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        scanRadarNow()
                    } label: {
                        if isScanning {
                            ProgressView().scaleEffect(0.8)
                        } else {
                            Label("Scan", systemImage: "antenna.radiowaves.left.and.right")
                        }
                    }
                    .disabled(isScanning)
                }
            }
            .overlay(alignment: .top) {
                if let toast {
                    Text(toast)
                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 15)
                        .padding(.vertical, 9)
                        .background(Capsule().fill(ProspectraPalette.cobalt))
                        .padding(.top, 6)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
        }
        .task { await loadMission() }
    }

    private func segPill(_ title: String, count: Int, idx: Int) -> some View {
        let active = tab == idx
        return Button {
            Haptics.tap()
            withAnimation(.spring(response: 0.32, dampingFraction: 0.78)) { tab = idx }
        } label: {
            Text("\(title) (\(count))")
                .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                .foregroundStyle(active ? .white : ProspectraPalette.textSecondary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .background {
                    if active {
                        Capsule()
                            .fill(ProspectraPalette.cobalt)
                            .matchedGeometryEffect(id: "mission_seg", in: missionNS)
                    }
                }
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func radarList(_ items: [RadarOpportunityItem]) -> some View {
        if items.isEmpty {
            VStack(spacing: 12) {
                OrbitalRadarRing(size: 48, color: ProspectraPalette.ice)
                Text("No Hiring Posts Cached Yet")
                    .font(.system(size: 16, weight: .bold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text("Tap Scan to hunt live Reddit & IndieHackers posts from buyers asking for a web developer right now.")
                    .font(.system(size: 13))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .multilineTextAlignment(.center)
                Button("Scan Live Buyers Now") { scanRadarNow() }
                    .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 10)
                    .background(Capsule().fill(ProspectraPalette.brandGradient))
            }
            .frame(maxWidth: .infinity)
            .designerCard(radius: 22, padding: 24)
        } else {
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        PillTag(text: item.source, color: ProspectraPalette.ice)
                        if let b = item.budgetHint {
                            PillTag(text: b, color: ProspectraPalette.emerald)
                        }
                        Spacer()
                        if item.status == "replied" {
                            PillTag(text: "REPLIED", color: ProspectraPalette.emerald)
                        }
                    }

                    Text(item.title)
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)

                    if !item.snippet.isEmpty {
                        Text(item.snippet)
                            .font(.system(size: 12.5))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                            .lineLimit(3)
                    }

                    HStack(spacing: 8) {
                        Button {
                            UIPasteboard.general.string = item.suggestedPitch
                            Haptics.success()
                            showToast("Tailored pitch copied! Opening post…")
                            if let url = URL(string: item.url) { openURL(url) }
                            Task { try? await api.markRadarStatus(id: item.id, status: "replied") }
                        } label: {
                            Label("Copy Pitch & Open Post", systemImage: "paperplane.fill")
                                .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 10)
                                .background(Capsule().fill(ProspectraPalette.brandGradient))
                        }
                        .buttonStyle(TactileButtonStyle())
                    }
                }
                .designerCard(radius: 20, padding: 15)
            }
        }
    }

    @ViewBuilder
    private func whatsappList(_ items: [MissionWhatsAppItem]) -> some View {
        if items.isEmpty {
            Text("No verified WhatsApp leads queued yet — Autopilot is probing phone numbers automatically.")
                .font(.system(size: 13.5))
                .foregroundStyle(ProspectraPalette.textSecondary)
                .frame(maxWidth: .infinity)
                .designerCard(radius: 20, padding: 22)
        } else {
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) {
                        BrandAvatarView(name: item.businessName, size: 38)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.businessName)
                                .font(.system(size: 15, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(item.city)
                                .font(.system(size: 12))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        Spacer()
                        if let v = item.auditViews, v > 0 {
                            PillTag(text: "🔥 \(v) views", color: ProspectraPalette.coral)
                        }
                    }

                    Text(item.message)
                        .font(.system(size: 12.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(3)

                    HStack(spacing: 8) {
                        if let waStr = item.whatsappSendUrl, let url = URL(string: waStr) {
                            Button {
                                Haptics.success()
                                openURL(url)
                            } label: {
                                Label("Send on WhatsApp", systemImage: "message.fill")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(ProspectraPalette.emerald))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                        if let auditURL = URL(string: item.auditUrl + "?preview=true") {
                            Button {
                                Haptics.tap()
                                openURL(auditURL)
                            } label: {
                                Text("Audit")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.ice)
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(ProspectraPalette.cobalt.opacity(0.18)))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                    }
                }
                .designerCard(radius: 20, padding: 15)
            }
        }
    }

    @ViewBuilder
    private func socialAndFollowupList(_ items: [MissionSocialItem]) -> some View {
        if items.isEmpty {
            Text("No Instagram / Contact Form leads queued yet.")
                .font(.system(size: 13.5))
                .foregroundStyle(ProspectraPalette.textSecondary)
                .frame(maxWidth: .infinity)
                .designerCard(radius: 20, padding: 22)
        } else {
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) {
                        BrandAvatarView(name: item.businessName, size: 38)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.businessName)
                                .font(.system(size: 15, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(item.city)
                                .font(.system(size: 12))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        Spacer()
                        PillTag(text: item.channel, color: ProspectraPalette.amber)
                    }

                    Text(item.message)
                        .font(.system(size: 12.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(3)

                    Button {
                        UIPasteboard.general.string = item.message
                        Haptics.success()
                        showToast("Message + Audit link copied!")
                        if let s = item.actionUrl, let url = URL(string: s) { openURL(url) }
                    } label: {
                        Label("Copy Message & Open \(item.channel)", systemImage: "arrow.up.right.square.fill")
                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(.white)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 10)
                            .background(Capsule().fill(ProspectraPalette.cobalt))
                    }
                    .buttonStyle(TactileButtonStyle())
                }
                .designerCard(radius: 20, padding: 15)
            }
        }
    }

    private func loadMission() async {
        isLoading = mission == nil
        mission = try? await api.fetchDailyMission()
        isLoading = false
    }

    private func scanRadarNow() {
        Haptics.impact()
        isScanning = true
        Task {
            try? await api.triggerRadarScan()
            await loadMission()
            Haptics.success()
            showToast("Live hiring radar refreshed!")
            isScanning = false
        }
    }

    private func showToast(_ text: String) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { toast = text }
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            withAnimation { toast = nil }
        }
    }
}
