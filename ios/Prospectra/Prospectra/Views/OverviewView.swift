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
    @State private var isHuntingInstant = false
    @State private var lastHuntBanner: String? = nil
    @State private var lastHuntedAt: String? = nil
    @State private var recentHuntedLeads: [LeadItem] = []
    @State private var showRecentHunted = false
    @State private var globeSpin = false
    @State private var targetPulse = false
    @State private var chartMode: Int = 0 // 0 = Curve, 1 = Bars
    @State private var selectedStage: String? = nil
    @State private var chartRevealed = false
    @State private var revealedStageCount: Int = 0
    @State private var dotHaloPulse = false
    @State private var iconSonarPulse = false
    @State private var progressAnimated: Double = 0
    @State private var heroDrag: CGSize = .zero
    @State private var burstTrigger = 0
    @State private var trackSweep: CGFloat = -0.35
    @State private var toastMessage: String?
    @State private var nowTick = Date()
    @State private var showMissionHub = false
    @State private var showCampaignStudio = false
    @State private var openCampaignBuilder = false
    @Namespace private var chartNS
    @Environment(\.scenePhase) private var scenePhase

    private let liveSyncTimer = Timer.publish(every: 15, on: .main, in: .common).autoconnect()
    private let clockTimer = Timer.publish(every: 5, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(spacing: 14) {
                        topBrandHeader

                        if let ov = overview {
                            // 1. Liquid Glass + Ocean Gradient Hero Card (Zero moving borders/boxes)
                            heroWalletCard(ov)
                                .staggerEntrance(index: 0)
                                .creativeScrollMotion()

                            // 2. 24/7 Active Client-Hunting & After-Cap Hustle Card
                            afterCapHustleCard(ov)
                                .staggerEntrance(index: 1)
                                .creativeScrollMotion()

                            // 2b. Self-Serve Campaigns & Pipeline Generator Studio Card
                            campaignStudioCard(ov)
                                .staggerEntrance(index: 2)
                                .creativeScrollMotion()

                            // 3. Interactive Drag-Scrubbable Analytics Chart
                            analyticsChartCard(ov)
                                .staggerEntrance(index: 3)
                                .creativeScrollMotion()

                            // 4. Jewel-Gradient 2x2 Bento KPI Grid
                            bentoKPIGrid(ov)
                                .staggerEntrance(index: 4)
                                .creativeScrollMotion()

                            // 5. Clickable Verification Telemetry
                            if let acc = ov.accuracyMetrics {
                                telemetrySection(acc)
                                    .staggerEntrance(index: 5)
                                    .creativeScrollMotion()
                            }

                            // 6. Recent Activity Feed
                            if let logs = ov.recentLogs, !logs.isEmpty {
                                activityFeedSection(Array(logs.prefix(6)))
                                    .staggerEntrance(index: 6)
                                    .creativeScrollMotion()
                            }
                        } else if isLoading {
                            LuxuryPreloaderView()
                                .padding(.top, 44)
                        } else {
                            emptyErrorCard
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.top, 8)
                    .padding(.bottom, 118)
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
        .sheet(isPresented: $showCampaignStudio, onDismiss: { openCampaignBuilder = false }) {
            CampaignsView(openBuilderOnAppear: openCampaignBuilder) {
                Task { await loadOverview(silent: true) }
            }
        }
        .sheet(isPresented: $showRecentHunted) {
            RecentHuntedClientsSheet(
                initialLeads: recentHuntedLeads,
                huntedAtLabel: FetchedDateFormatter.label(for: lastHuntedAt)
            )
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
            BrandLogoView(size: 38, animated: true)

            VStack(alignment: .leading, spacing: 1) {
                Text("PROSPECTRA")
                    .font(.system(size: 15.5, weight: .bold, design: .rounded))
                    .tracking(1.3)
                    .foregroundStyle(ProspectraPalette.textPrimary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
                Text("BY MHIDE")
                    .font(.system(size: 9, weight: .semibold, design: .rounded))
                    .tracking(1.4)
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 6)

            Button {
                Haptics.impact()
                openCampaignBuilder = false
                showCampaignStudio = true
            } label: {
                Image(systemName: "target")
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(ProspectraPalette.modernGreen)
                    .frame(width: 32, height: 32)
                    .liquidGlassCapsule(interactive: true)
            }
            .buttonStyle(TactileButtonStyle())

            if let ov = overview {
                HStack(spacing: 6) {
                    if api.isLiveSyncing {
                        ProgressView()
                            .scaleEffect(0.62)
                            .tint(ProspectraPalette.emerald)
                    } else {
                        LivePulseDot(
                            color: ov.status.globalPause ? ProspectraPalette.amber : ProspectraPalette.emerald,
                            size: 6
                        )
                    }
                    Text(ov.status.globalPause ? "PAUSED" : syncedAgoLabel)
                        .font(.system(size: 9.5, weight: .semibold, design: .rounded))
                        .tracking(0.5)
                        .foregroundStyle(.white.opacity(0.95))
                        .lineLimit(1)
                        .contentTransition(.numericText())
                }
                .padding(.horizontal, 11)
                .padding(.vertical, 6)
                .liquidGlassCapsule(interactive: false)
                .animation(.spring(response: 0.32, dampingFraction: 0.8), value: api.isLiveSyncing)
            }
        }
        .padding(.top, 4)
    }

    // MARK: - Revolut Metal / Apple Card Hero Pass

    private func heroWalletCard(_ ov: OverviewResponse) -> some View {
        let cap = max(ov.status.dailyCap, 1)
        let sent = ov.status.sentToday
        let targetProgress = min(Double(sent) / Double(cap), 1.0)

        return VStack(alignment: .leading, spacing: 15) {
                HStack(spacing: 10) {
                    HStack(spacing: 6.5) {
                        LiveSignalWave(
                            color: ov.autopilot.enabled ? ProspectraPalette.modernGreen : ProspectraPalette.amber,
                            active: ov.autopilot.enabled
                        )
                        Text(ov.autopilot.enabled ? "AUTOPILOT ACTIVE" : "STANDBY")
                            .font(.system(size: 10, weight: .semibold, design: .rounded))
                            .tracking(0.9)
                            .foregroundStyle(.white.opacity(0.92))
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .liquidGlassCapsule(interactive: false)

                    Spacer(minLength: 6)

                    Text(ov.status.senderEmail)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.82)
                }

                // Clear Hierarchy: Daily Quota Metric vs Supporting Totals vs Ring Gauge
                HStack(alignment: .center, spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("TODAY'S SEND QUOTA")
                            .font(.system(size: 9.5, weight: .semibold, design: .rounded))
                            .tracking(1.1)
                            .foregroundStyle(ProspectraPalette.textMuted)
                        HStack(alignment: .firstTextBaseline, spacing: 5) {
                            AnimatedCountText(
                                value: sent,
                                font: .system(size: 44, weight: .bold, design: .rounded),
                                color: .white
                            )
                            Text("/ \(cap)")
                                .font(.system(size: 19, weight: .semibold, design: .rounded))
                                .foregroundStyle(Color.white.opacity(0.45))
                        }
                        Text("\(ov.funnel.sentTotal) total sent all-time")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                        if let mbCount = ov.status.activeMailboxCount, mbCount > 1 {
                            HStack(spacing: 4) {
                                Image(systemName: "arrow.triangle.2.circlepath.circle.fill")
                                    .font(.system(size: 10))
                                    .foregroundStyle(ProspectraPalette.emerald)
                                Text("\(mbCount) Mailboxes · Auto-Failover Active")
                                    .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.emerald)
                            }
                            .padding(.top, 1)
                        }
                    }
                    Spacer()
                    VStack(spacing: 4) {
                        AnimatedRingGauge(
                            progress: targetProgress,
                            size: 60,
                            lineWidth: 5.5,
                            accent: ProspectraPalette.modernGreen
                        )
                        Text("OF CAP")
                            .font(.system(size: 8.5, weight: .semibold, design: .rounded))
                            .tracking(0.9)
                            .foregroundStyle(ProspectraPalette.textMuted)
                    }
                }

                // 60fps Liquid-Plasma Progress Bar (Dual Traveling Light Waves + Breathing Comet Tip)
                LiquidPlasmaProgressBar(progress: progressAnimated)
                    .onAppear {
                        withAnimation(.spring(response: 0.85, dampingFraction: 0.78).delay(0.10)) {
                            progressAnimated = targetProgress
                        }
                    }
                    .onChange(of: targetProgress) { _, newVal in
                        withAnimation(.spring(response: 0.65, dampingFraction: 0.78)) {
                            progressAnimated = newVal
                        }
                    }

                // Crisp White Primary CTA + Pure Liquid Glass Secondary CTA
                HStack(spacing: 10) {
                    Button {
                        runQuickAction("Autopilot cycle triggered", celebrate: true) {
                            try await api.runAutopilotNow()
                        }
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "bolt.fill")
                                .font(.system(size: 12, weight: .bold))
                                .foregroundStyle(ProspectraPalette.modernGreenDeep)
                                .symbolEffect(.bounce, value: burstTrigger)
                            Text(isRunningAction ? "Running…" : "Run Cycle")
                                .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                        }
                        .foregroundStyle(Color.black)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 11.5)
                        .background(Capsule().fill(Color.white))
                        .metallicShimmer()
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
                                .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                        }
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 11.5)
                        .liquidGlassCapsule(interactive: true)
                    }
                    .buttonStyle(TactileButtonStyle())
                    .disabled(isSyncingInbox)
                }
            }
            .padding(20)
            .overlay {
                // Subtle interactive Apple-Card silver specular reflection when tilting with finger
                RoundedRectangle(cornerRadius: 26, style: .continuous)
                    .fill(
                        RadialGradient(
                            colors: [
                                Color.white.opacity(heroDrag == .zero ? 0.0 : 0.14),
                                .clear
                            ],
                            center: UnitPoint(
                                x: min(max(0.5 + heroDrag.width / 220.0, 0.1), 0.9),
                                y: min(max(0.5 + heroDrag.height / 180.0, 0.1), 0.9)
                            ),
                            startRadius: 5,
                            endRadius: 190
                        )
                    )
                    .allowsHitTesting(false)
            }
            .overlay {
                AnimatedBorderBeam(cornerRadius: 26, color: ProspectraPalette.modernGreen)
            }
            .liquidGlassCard(radius: 26)
            .scaleEffect(heroDrag == .zero ? 1.0 : 0.985)
            .rotation3DEffect(
                .degrees(Double(-heroDrag.height / 14.0)),
                axis: (x: 1, y: 0, z: 0),
                perspective: 0.6
            )
            .rotation3DEffect(
                .degrees(Double(heroDrag.width / 14.0)),
                axis: (x: 0, y: 1, z: 0),
                perspective: 0.6
            )
            .simultaneousGesture(
                DragGesture(minimumDistance: 6)
                    .onChanged { val in
                        withAnimation(.interactiveSpring(response: 0.22, dampingFraction: 0.7)) {
                            heroDrag = CGSize(
                                width: min(max(val.translation.width, -70), 70),
                                height: min(max(val.translation.height, -50), 50)
                            )
                        }
                    }
                    .onEnded { _ in
                        withAnimation(.spring(response: 0.45, dampingFraction: 0.62)) {
                            heroDrag = .zero
                        }
                    }
            )
    }

    // MARK: - 24/7 Web & Mobile App Client Hunter Card + Instant Hunt Button

    private func afterCapHustleCard(_ ov: OverviewResponse) -> some View {
        let capReached = ov.status.dailyCap > 0 && ov.status.sentToday >= ov.status.dailyCap

        return VStack(alignment: .leading, spacing: 13) {
            HStack(alignment: .top, spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(Color.white.opacity(0.08))
                        .frame(width: 40, height: 40)
                        .overlay {
                            Circle()
                                .stroke(Color.white.opacity(iconSonarPulse ? 0.0 : 0.38), lineWidth: 1.3)
                                .frame(width: 16, height: 16)
                                .scaleEffect(iconSonarPulse ? 2.35 : 0.65)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .strokeBorder(Color.white.opacity(globeSpin ? 0.28 : 0.11), lineWidth: 0.85)
                        )
                    if isHuntingInstant {
                        OrbitalRadarRing(size: 22, color: .white)
                    } else {
                        Image(systemName: capReached ? "bolt.shield.fill" : "globe")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(capReached ? ProspectraPalette.emerald : .white)
                            .rotation3DEffect(
                                .degrees(globeSpin ? 24 : -24),
                                axis: (x: 0.18, y: 1.0, z: 0.08)
                            )
                            .floatingIcon(amplitude: 2.2, duration: 2.2)
                    }
                }
                .onAppear {
                    withAnimation(.easeInOut(duration: 2.6).repeatForever(autoreverses: true)) {
                        globeSpin = true
                    }
                    withAnimation(.easeOut(duration: 1.85).repeatForever(autoreverses: false)) {
                        iconSonarPulse = true
                    }
                }

                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .center, spacing: 8) {
                        Text(capReached ? "After-Cap Hunting" : "Web & Mobile App Hunter")
                            .font(.system(size: 14.5, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .lineLimit(2)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        PillTag(text: "WEB + APPS", color: .white)
                    }
                    Text(
                        capReached
                            ? "Daily email cap hit — sniping 4★+ broken sites, WhatsApp leads & 24h app/web buyers."
                            : "Snipes 4★+ broken/SSL-dead sites, mobile app candidates & live 24h hiring posts."
                    )
                    .font(.system(size: 12.5))
                    .lineSpacing(2)
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                }
            }

            if isHuntingInstant {
                InstantHuntLiveOverlay()
                    .transition(.asymmetric(
                        insertion: .scale(scale: 0.94).combined(with: .opacity),
                        removal: .opacity
                    ))
            } else if let lastHuntBanner {
                Button {
                    Haptics.impact()
                    showRecentHunted = true
                } label: {
                    HStack(spacing: 8) {
                        LivePulseDot(color: ProspectraPalette.modernGreen, size: 6.5)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(lastHuntBanner)
                                .font(.system(size: 11.5, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                            Text("Tap to view clients & fetch times (\(FetchedDateFormatter.label(for: lastHuntedAt)))")
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(ProspectraPalette.modernGreenMint)
                                .lineLimit(1)
                        }
                        Spacer()
                        Image(systemName: "chevron.right")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(ProspectraPalette.modernGreen)
                    }
                    .padding(.horizontal, 13)
                    .padding(.vertical, 9.5)
                    .background(
                        RoundedRectangle(cornerRadius: 15, style: .continuous)
                            .fill(ProspectraPalette.modernGreen.opacity(0.11))
                            .overlay(
                                RoundedRectangle(cornerRadius: 15, style: .continuous)
                                    .strokeBorder(ProspectraPalette.modernGreen.opacity(0.32), lineWidth: 0.9)
                            )
                    )
                }
                .buttonStyle(TactileButtonStyle())
                .transition(.scale(scale: 0.94).combined(with: .opacity))
            }

            HStack(spacing: 9) {
                Button {
                    triggerInstantHunt()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: isHuntingInstant ? "dot.radiowaves.left.and.right" : "bolt.horizontal.circle.fill")
                            .font(.system(size: 13, weight: .bold))
                            .symbolEffect(.bounce, value: isHuntingInstant)
                        Text(isHuntingInstant ? "Hunting…" : "Hunt Clients Now")
                            .font(.system(size: 12.5, weight: .bold, design: .rounded))
                    }
                    .foregroundStyle(Color.black)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11.5)
                    .background(Capsule().fill(Color.white))
                    .shadow(color: Color.white.opacity(0.18), radius: 10, x: 0, y: 4)
                    .metallicShimmer()
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(isHuntingInstant)

                Button {
                    Haptics.impact()
                    showMissionHub = true
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "scope")
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.modernGreen)
                        Text("Radar & Mission")
                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                    }
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11.5)
                    .liquidGlassCapsule(interactive: true)
                }
                .buttonStyle(TactileButtonStyle())
            }
        }
        .designerCard(radius: 22, padding: 16)
        .animation(.spring(response: 0.36, dampingFraction: 0.78), value: isHuntingInstant)
    }

    // MARK: - Self-Serve Campaigns & Pipeline Generator Studio Card

    private func campaignStudioCard(_ ov: OverviewResponse) -> some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack(alignment: .top, spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(ProspectraPalette.modernGreen.opacity(targetPulse ? 0.22 : 0.12))
                        .frame(width: 40, height: 40)
                        .overlay {
                            Circle()
                                .stroke(ProspectraPalette.modernGreen.opacity(iconSonarPulse ? 0.0 : 0.55), lineWidth: 1.35)
                                .frame(width: 15, height: 15)
                                .scaleEffect(iconSonarPulse ? 2.4 : 0.65)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .strokeBorder(ProspectraPalette.modernGreen.opacity(targetPulse ? 0.52 : 0.22), lineWidth: 0.9)
                        )
                    Image(systemName: "target")
                        .font(.system(size: 16.5, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.modernGreen)
                        .scaleEffect(targetPulse ? 1.13 : 0.95)
                        .floatingIcon(amplitude: 2.0, duration: 2.0)
                }
                .onAppear {
                    withAnimation(.easeInOut(duration: 2.0).repeatForever(autoreverses: true)) {
                        targetPulse = true
                    }
                }

                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .center, spacing: 8) {
                        Text("Campaign Studio")
                            .font(.system(size: 14.5, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .lineLimit(1)
                        Spacer(minLength: 4)
                        PillTag(text: "\(ov.funnel.campaigns) ACTIVE", color: ProspectraPalette.modernGreen)
                    }
                    Text("Create your own global Web & Mobile App campaigns and generate leads on demand.")
                        .font(.system(size: 12.5))
                        .lineSpacing(2)
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            HStack(spacing: 9) {
                Button {
                    Haptics.impact()
                    openCampaignBuilder = true
                    showCampaignStudio = true
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "plus.circle.fill")
                            .font(.system(size: 13, weight: .bold))
                        Text("New Campaign")
                            .font(.system(size: 12.5, weight: .bold, design: .rounded))
                    }
                    .foregroundStyle(Color.black)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11.5)
                    .background(Capsule().fill(Color.white))
                    .shadow(color: Color.white.opacity(0.18), radius: 10, x: 0, y: 4)
                    .metallicShimmer()
                }
                .buttonStyle(TactileButtonStyle())

                Button {
                    Haptics.impact()
                    openCampaignBuilder = false
                    showCampaignStudio = true
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "play.circle.fill")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.modernGreen)
                        Text("Manage & Run")
                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                    }
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11)
                    .liquidGlassCapsule(interactive: true)
                }
                .buttonStyle(TactileButtonStyle())
            }
        }
        .designerCard(radius: 22, padding: 16)
    }

    // MARK: - Interactive Swift Charts Analytics Card with Animated Reveal

    private func analyticsChartCard(_ ov: OverviewResponse) -> some View {
        let rawStages: [(String, Int, Color)] = [
            ("Found",   ov.funnel.found,          ProspectraPalette.emerald),
            ("Hot",     ov.funnel.hot,            ProspectraPalette.coral),
            ("Emails",  ov.funnel.verifiedEmails, ProspectraPalette.emerald),
            ("Queue",   ov.funnel.draftsWaiting,  ProspectraPalette.amber),
            ("Sent",    ov.funnel.sentTotal,      ProspectraPalette.emerald),
            ("Replies", ov.funnel.replied,        ProspectraPalette.emerald),
        ]
        let points: [FunnelChartPoint] = rawStages.enumerated().map { idx, item in
            .init(
                stage: item.0,
                value: idx < revealedStageCount ? item.1 : 0,
                color: item.2
            )
        }
        let selectedPoint = points.first { $0.stage == selectedStage }

        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Pipeline Analytics")
                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                    if let sp = selectedPoint {
                        Text("\(sp.stage) · \(sp.value)")
                            .font(.system(size: 12, weight: .bold, design: .rounded))
                            .foregroundStyle(ProspectraPalette.emerald)
                            .transition(.opacity.combined(with: .scale))
                    } else {
                        Text("\(ov.funnel.campaigns) active campaign(s) · drag chart to inspect")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                    }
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
                if let selectedStage, selectedStage == pt.stage {
                    RuleMark(x: .value("Selected", selectedStage))
                        .lineStyle(StrokeStyle(lineWidth: 1.3, dash: [4, 3]))
                        .foregroundStyle(ProspectraPalette.emerald.opacity(0.8))
                }

                if chartMode == 0 {
                    AreaMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .interpolationMethod(.catmullRom)
                    .foregroundStyle(
                        LinearGradient(
                            colors: [ProspectraPalette.emerald.opacity(0.24), Color.white.opacity(0.06), .clear],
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
                    .foregroundStyle(
                        LinearGradient(
                            colors: [Color.white, ProspectraPalette.emerald],
                            startPoint: .leading,
                            endPoint: .trailing
                        )
                    )

                    // Outer breathing emerald halo around each node (Zero timer invalidation — silky 120Hz)
                    PointMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .symbolSize(selectedStage == pt.stage ? 195 : (dotHaloPulse ? 125 : 68))
                    .foregroundStyle(ProspectraPalette.emerald.opacity(selectedStage == pt.stage ? 0.36 : (dotHaloPulse ? 0.16 : 0.32)))

                    // Crisp Emerald Green Core Dot
                    PointMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .symbolSize(selectedStage == pt.stage ? 96 : 48)
                    .foregroundStyle(ProspectraPalette.emerald)
                } else {
                    BarMark(
                        x: .value("Stage", pt.stage),
                        y: .value("Count", pt.value)
                    )
                    .cornerRadius(7)
                    .foregroundStyle(
                        LinearGradient(
                            colors: [ProspectraPalette.emerald, Color.white.opacity(0.45)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .opacity(selectedStage == nil || selectedStage == pt.stage ? 1.0 : 0.45)
                }
            }
            .chartXSelection(value: $selectedStage)
            .onChange(of: selectedStage) { _, newVal in
                if newVal != nil { Haptics.tick() }
            }
            .animation(.spring(response: 0.58, dampingFraction: 0.76), value: revealedStageCount)
            .animation(.easeInOut(duration: 1.6), value: dotHaloPulse)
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
                withAnimation(.easeInOut(duration: 1.6).repeatForever(autoreverses: true)) {
                    dotHaloPulse = true
                }
                guard !chartRevealed else {
                    revealedStageCount = 6
                    return
                }
                chartRevealed = true
                // Sequential wave cascade across the 6 pipeline dots
                for step in 1...6 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + Double(step) * 0.075) {
                        withAnimation(.spring(response: 0.55, dampingFraction: 0.74)) {
                            revealedStageCount = step
                        }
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
                .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                .padding(.horizontal, 11)
                .padding(.vertical, 5)
                .background {
                    if active {
                        Capsule()
                            .fill(Color.white)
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
                color: ProspectraPalette.sky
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
                            .fill(
                                LinearGradient(
                                    colors: [color.opacity(0.28), color.opacity(0.08)],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                            .frame(width: 34, height: 34)
                            .scaleEffect(dotHaloPulse ? 1.05 : 0.97)
                        Image(systemName: icon)
                            .font(.system(size: 14, weight: .bold))
                            .foregroundStyle(color)
                            .symbolEffect(.bounce.up.byLayer, value: api.syncPulseCount)
                            .floatingIcon(amplitude: 1.3, duration: 2.3)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.textMuted)
                }

                VStack(alignment: .leading, spacing: 2) {
                    AnimatedCountText(
                        value: value,
                        font: .system(size: 28, weight: .bold, design: .rounded),
                        color: ProspectraPalette.textPrimary
                    )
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
            .designerCard(radius: 20, padding: 15, accent: color)
        }
        .buttonStyle(TactileButtonStyle(scale: 0.96))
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
                ForEach(Array(items.enumerated()), id: \.element.0) { idx, item in
                    Button {
                        Haptics.tap()
                        telemetryRoute = TelemetryRoute(key: item.0, title: item.1)
                        selectedTab = 2
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                if idx == 0 {
                                    LivePulseDot(color: item.3, size: 6)
                                } else {
                                    Circle().fill(item.3).frame(width: 6, height: 6)
                                }
                                Spacer()
                            }
                            AnimatedCountText(
                                value: item.2,
                                font: .system(size: 20, weight: .bold, design: .rounded),
                                color: ProspectraPalette.textPrimary
                            )
                            Text(item.1)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .lineLimit(1)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .designerCard(radius: 16, padding: 12)
                    }
                    .buttonStyle(TactileButtonStyle(scale: 0.94))
                    .staggerEntrance(index: idx)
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
                                .fill((idx == 0 ? ProspectraPalette.emerald : Color.white).opacity(0.12))
                                .frame(width: 34, height: 34)
                            Image(systemName: iconForEvent(log.eventType))
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(idx == 0 ? ProspectraPalette.emerald : .white)
                                .symbolEffect(.pulse, value: idx == 0 ? api.syncPulseCount : 0)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(log.eventType.replacingOccurrences(of: "_", with: " ").capitalized)
                                    .font(.system(size: 13.5, weight: .semibold))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                if idx == 0 {
                                    LivePulseDot(color: ProspectraPalette.emerald, size: 5.5)
                                }
                            }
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
                    .staggerEntrance(index: idx)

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
            .foregroundStyle(Color.black)
            .padding(.horizontal, 20)
            .padding(.vertical, 9)
            .background(Capsule().fill(Color.white))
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

    private func triggerInstantHunt() {
        Haptics.impact()
        withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
            isHuntingInstant = true
        }
        Task {
            do {
                let res = try await api.runInstantHunt()
                Haptics.success()
                burstTrigger += 1
                await loadOverview()
                let freshLeads = res.recentLeads ?? []
                let summary = "\(res.campaignName): +\(res.draftsCreated) drafts · \(res.hotOrUrgent) hot · \(res.radarTotal) buyers"
                withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                    recentHuntedLeads = freshLeads
                    lastHuntedAt = res.huntedAt ?? ISO8601DateFormatter().string(from: Date())
                    lastHuntBanner = summary
                    toastMessage = "Hunt complete — tap banner to view!"
                }
                try? await Task.sleep(nanoseconds: 2_600_000_000)
                withAnimation { toastMessage = nil }
            } catch {
                // Fallback gracefully to Autopilot + Radar scan if older cloud deploy is waking up
                try? await api.triggerRadarScan()
                try? await api.runAutopilotNow()
                let fallbackLeads = (try? await api.fetchLeads(sort: "newest", limit: 20)) ?? []
                Haptics.success()
                burstTrigger += 1
                await loadOverview()
                withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                    recentHuntedLeads = fallbackLeads
                    lastHuntedAt = ISO8601DateFormatter().string(from: Date())
                    lastHuntBanner = "Sweep complete · \(fallbackLeads.count) recent client(s)"
                    toastMessage = "Client sweep complete!"
                }
                try? await Task.sleep(nanoseconds: 2_400_000_000)
                withAnimation { toastMessage = nil }
            }
            withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                isHuntingInstant = false
            }
        }
    }
}

// MARK: - Recent Hunted Clients Sheet (Exact Day & Time Fetched + 1-Tap Send Email)

private struct RecentHuntedClientsSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    let initialLeads: [LeadItem]
    let huntedAtLabel: String

    @State private var leads: [LeadItem] = []
    @State private var filter = 0 // 0 = All Recent, 1 = Today, 2 = Hot/Urgent, 3 = App Fit, 4 = Email Ready
    @State private var isLoading = false
    @State private var quickEmailDraft: QuickEmailDraft?
    @State private var sentLeadIds: Set<Int> = []
    @State private var approvedLeadIds: Set<Int> = []
    @State private var busyLeadIds: Set<Int> = []
    @State private var toast: String?
    @Namespace private var recNS

    private let filterLabels = ["All Recent", "Today", "Hot", "App Fit", "Email"]

    private var filteredLeads: [LeadItem] {
        switch filter {
        case 1: return leads.filter { FetchedDateFormatter.isToday($0.createdAt) }
        case 2: return leads.filter { $0.needBucket.lowercased() == "hot" }
        case 3: return leads.filter { ($0.opportunityType ?? "").uppercased().contains("MOBILE_APP") }
        case 4: return leads.filter { !($0.primaryEmail ?? "").isEmpty }
        default: return leads
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Header Sonar Card
                    HStack(spacing: 14) {
                        ZStack {
                            RadarRippleRings(color: ProspectraPalette.modernGreen, size: 32)
                            Circle()
                                .fill(ProspectraPalette.modernGreen.opacity(0.2))
                                .frame(width: 34, height: 34)
                            Image(systemName: "bolt.horizontal.circle.fill")
                                .font(.system(size: 16, weight: .bold))
                                .foregroundStyle(ProspectraPalette.modernGreen)
                        }
                        .frame(width: 44, height: 44)

                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(leads.count) Recent Client(s)")
                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                                .contentTransition(.numericText())
                            Text("Last hunt: \(huntedAtLabel)")
                                .font(.system(size: 11.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.modernGreenMint)
                        }
                        Spacer()
                    }
                    .designerCard(radius: 20, padding: 14)
                    .padding(.horizontal, 18)

                    // Sliding Filter Pills
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 7) {
                            ForEach(0..<filterLabels.count, id: \.self) { idx in
                                let active = filter == idx
                                Button {
                                    Haptics.tick()
                                    withAnimation(.spring(response: 0.28, dampingFraction: 0.78)) { filter = idx }
                                } label: {
                                    Text(filterLabels[idx])
                                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                                        .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                        .padding(.horizontal, 14)
                                        .padding(.vertical, 7.5)
                                        .background {
                                            if active {
                                                Capsule()
                                                    .fill(ProspectraPalette.modernGreenGradient)
                                                    .matchedGeometryEffect(id: "recent_filter", in: recNS)
                                            } else {
                                                Capsule().fill(ProspectraPalette.surface)
                                            }
                                        }
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.horizontal, 18)
                    }

                    if isLoading && leads.isEmpty {
                        LuxuryPreloaderView()
                        Spacer()
                    } else if filteredLeads.isEmpty {
                        Text("No clients match this filter yet — run another Hunt or switch to All Recent.")
                            .font(.system(size: 13))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                            .multilineTextAlignment(.center)
                            .frame(maxWidth: .infinity)
                            .designerCard(radius: 22, padding: 24)
                            .padding(.horizontal, 18)
                        Spacer()
                    } else {
                        ScrollView(showsIndicators: false) {
                            LazyVStack(spacing: 11) {
                                ForEach(Array(filteredLeads.enumerated()), id: \.element.id) { idx, lead in
                                    SwipeActionsRow(
                                        onDelete: { deleteLead(lead) }
                                    ) {
                                        recentClientCard(lead)
                                    }
                                    .staggerEntrance(index: min(idx, 6))
                                    .creativeScrollMotion()
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, 32)
                        }
                    }
                }
                .padding(.top, 8)
            }
            .navigationTitle("Recent Hunted Clients")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        Task { await refreshNewest() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                }
            }
            .overlay(alignment: .top) {
                if let toast {
                    Text(toast)
                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(Color.black)
                        .padding(.horizontal, 15)
                        .padding(.vertical, 9)
                        .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                        .padding(.top, 6)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .sheet(item: $quickEmailDraft) { qd in
                QuickSendEmailSheet(draft: qd) { sentTo in
                    if let lid = qd.leadId { sentLeadIds.insert(lid) }
                    showToast("Sent email to \(sentTo)!")
                }
            }
        }
        .task {
            leads = initialLeads
            if leads.isEmpty {
                await refreshNewest()
            }
        }
    }

    private func recentClientCard(_ lead: LeadItem) -> some View {
        let alreadySent = sentLeadIds.contains(lead.id) || lead.status.lowercased() == "sent"
        let alreadyApproved = approvedLeadIds.contains(lead.id) || lead.status.lowercased() == "queued"
        let isBusy = busyLeadIds.contains(lead.id)
        let isToday = FetchedDateFormatter.isToday(lead.createdAt)
        let isApp = (lead.opportunityType ?? "").uppercased().contains("MOBILE_APP")

        return VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 11) {
                BrandAvatarView(name: lead.businessName, size: 42)
                VStack(alignment: .leading, spacing: 2) {
                    Text(lead.businessName)
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Text("\(lead.city), \(lead.countryCode) · \(lead.nicheKey.replacingOccurrences(of: "_", with: " ").capitalized)")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(1)
                }
                Spacer()
                if let sc = lead.needScore {
                    MiniScoreRing(score: sc)
                }
            }

            HStack(spacing: 6) {
                HStack(spacing: 4) {
                    Image(systemName: "clock.fill")
                        .font(.system(size: 9.5))
                    Text(FetchedDateFormatter.label(for: lead.createdAt))
                        .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                }
                .foregroundStyle(isToday ? ProspectraPalette.modernGreen : ProspectraPalette.textMuted)
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .background(
                    Capsule().fill(isToday ? ProspectraPalette.modernGreen.opacity(0.14) : Color.white.opacity(0.06))
                )

                if isApp {
                    PillTag(text: "APP FIT", color: .white)
                } else if let ws = lead.websiteStatus, !ws.isEmpty {
                    PillTag(text: ws.replacingOccurrences(of: "_", with: " "), color: ws.contains("OFFLINE") || ws.contains("SSL") ? ProspectraPalette.coral : ProspectraPalette.ice)
                }
                if alreadySent {
                    PillTag(text: "SENT ✓", color: ProspectraPalette.modernGreen)
                } else if alreadyApproved {
                    PillTag(text: "APPROVED ✓", color: ProspectraPalette.emerald)
                }
                Spacer()
            }

            // Tappable Quick-Copy Email, Phone & Safari/Share Website Pills
            if (lead.primaryEmail != nil && !(lead.primaryEmail ?? "").isEmpty)
                || (lead.phone != nil && !(lead.phone ?? "").isEmpty)
                || (lead.websiteUrl != nil && !(lead.websiteUrl ?? "").isEmpty) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 7) {
                        if let em = lead.primaryEmail, !em.isEmpty {
                            Button {
                                UIPasteboard.general.string = em
                                Haptics.success()
                                showToast("Copied email: \(em)")
                            } label: {
                                Label(em, systemImage: "doc.on.doc.fill")
                                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                        if let ph = lead.phone, !ph.isEmpty {
                            Button {
                                UIPasteboard.general.string = ph
                                Haptics.success()
                                showToast("Copied number: \(ph)")
                            } label: {
                                Label(ph, systemImage: "phone.fill")
                                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                        if let rawSite = lead.websiteUrl, !rawSite.isEmpty,
                           let siteURL = URL(string: rawSite.hasPrefix("http") ? rawSite : "https://\(rawSite)") {
                            Button {
                                Haptics.tap()
                                openURL(siteURL)
                            } label: {
                                Label(siteURL.host ?? "Open Safari", systemImage: "safari.fill")
                                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.modernGreenMint)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(Capsule().fill(ProspectraPalette.modernGreen.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())

                            ShareLink(item: siteURL) {
                                Image(systemName: "square.and.arrow.up")
                                    .font(.system(size: 11, weight: .bold))
                                    .foregroundStyle(.white)
                                    .frame(width: 28, height: 26)
                                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                            }
                        }
                    }
                }
            }

            HStack(spacing: 8) {
                Button {
                    approveLead(lead)
                } label: {
                    HStack(spacing: 5) {
                        if isBusy {
                            ProgressView().scaleEffect(0.7).tint(.black)
                        } else {
                            Image(systemName: alreadyApproved ? "checkmark.circle.fill" : "checkmark")
                                .font(.system(size: 12, weight: .bold))
                        }
                        Text(alreadyApproved ? "Approved" : "Approve")
                            .font(.system(size: 12.5, weight: .bold, design: .rounded))
                    }
                    .foregroundStyle(Color.black)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(Capsule().fill(alreadyApproved ? ProspectraPalette.modernGreenMint : ProspectraPalette.emerald))
                    .metallicShimmer()
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(isBusy || alreadyApproved || alreadySent)

                Button {
                    Haptics.tap()
                    let subj = isApp ? "Branded mobile app for \(lead.businessName)" : "Quick note on \(lead.businessName)'s site"
                    let body = isApp
                        ? "Hi \(lead.businessName) team,\n\nI'm Mhide, an independent web & mobile app developer. Your site in \(lead.city) already looks solid — have you thought about giving repeat clients a simple branded iOS & Android app for 1-tap booking?\n\nBest,\nMhide\nWeb & Mobile App Developer"
                        : "Hi \(lead.businessName) team,\n\nI'm Mhide, an independent web & mobile app developer. While looking up \(lead.businessName) in \(lead.city), I spotted a quick improvement that could help more visitors get in touch easily.\n\nWould a brief written outline be useful?\n\nBest,\nMhide\nWeb & Mobile App Developer"
                    quickEmailDraft = QuickEmailDraft(
                        leadId: lead.id,
                        businessName: lead.businessName,
                        initialTo: lead.primaryEmail ?? "",
                        initialSubject: subj,
                        initialBody: body
                    )
                } label: {
                    Label(alreadySent ? "Again" : "Email", systemImage: "paperplane.fill")
                        .font(.system(size: 12.5, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 10)
                        .liquidGlassCapsule(interactive: true)
                }
                .buttonStyle(TactileButtonStyle())

                if let wa = lead.whatsappUrl, let url = URL(string: wa) {
                    Button {
                        Haptics.impact()
                        openURL(url)
                    } label: {
                        Image(systemName: "message.fill")
                            .font(.system(size: 13, weight: .bold))
                            .foregroundStyle(ProspectraPalette.modernGreen)
                            .frame(width: 38, height: 38)
                            .liquidGlassCapsule(interactive: true)
                    }
                    .buttonStyle(TactileButtonStyle())
                }

                Button {
                    deleteLead(lead)
                } label: {
                    Image(systemName: "trash.fill")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(ProspectraPalette.coral)
                        .frame(width: 38, height: 38)
                        .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(isBusy)
            }
        }
        .designerCard(radius: 20, padding: 15)
    }

    private func approveLead(_ lead: LeadItem) {
        Haptics.impact()
        busyLeadIds.insert(lead.id)
        Task {
            do {
                try await api.approveLeadToQueue(leadId: lead.id)
                Haptics.success()
                withAnimation(.spring(response: 0.3, dampingFraction: 0.78)) {
                    approvedLeadIds.insert(lead.id)
                }
                showToast("Approved \(lead.businessName) into Queue ✓")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast(error.localizedDescription)
            }
            busyLeadIds.remove(lead.id)
        }
    }

    private func deleteLead(_ lead: LeadItem) {
        Haptics.warning()
        busyLeadIds.insert(lead.id)
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            leads.removeAll { $0.id == lead.id }
            approvedLeadIds.remove(lead.id)
        }
        showToast("Deleted \(lead.businessName)")
        Task {
            do {
                try await api.deleteLead(id: lead.id)
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast(error.localizedDescription)
                await refreshNewest()
            }
            busyLeadIds.remove(lead.id)
        }
    }

    private func refreshNewest() async {
        isLoading = true
        if let list = try? await api.fetchLeads(sort: "newest", limit: 35) {
            withAnimation(.spring(response: 0.35, dampingFraction: 0.8)) {
                leads = list
            }
        }
        isLoading = false
    }

    private func showToast(_ text: String) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { toast = text }
        Task {
            try? await Task.sleep(nanoseconds: 2_200_000_000)
            withAnimation { toast = nil }
        }
    }
}

// MARK: - Live Hiring Radar & Zero-Cap Multi-Channel Mission Hub Sheet

private struct MissionRadarHubSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    @Environment(\.openURL) var openURL

    @State private var mission: DailyMissionResponse?
    @State private var tab = 0 // 0 = Global Radar, 1 = WhatsApp Blitz, 2 = Social & Follow-Up
    @State private var radarSignalFilter: String = "all" // all | hiring_post | new_company | web3_builder | linktree_brand | indie_mvp
    @State private var isLoading = true
    @State private var isScanning = false
    @State private var quickEmailDraft: QuickEmailDraft?
    @State private var toast: String?
    @Namespace private var missionNS

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Sliding 3-Tab Pill Bar
                    HStack(spacing: 4) {
                        segPill("Global Radar", count: mission?.radarOpportunities.count ?? 0, idx: 0)
                        segPill("WhatsApp", count: mission?.whatsappReady.count ?? 0, idx: 1)
                        segPill("DM / Form", count: (mission?.socialAndForm.count ?? 0) + (mission?.followupEscalations.count ?? 0), idx: 2)
                    }
                    .padding(4)
                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                    .padding(.horizontal, 18)

                    if isLoading && mission == nil {
                        LuxuryPreloaderView()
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
                        .foregroundStyle(Color.black)
                        .padding(.horizontal, 15)
                        .padding(.vertical, 9)
                        .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                        .padding(.top, 6)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .sheet(item: $quickEmailDraft) { qd in
                QuickSendEmailSheet(draft: qd) { sentTo in
                    showToast("Email sent to \(sentTo)!")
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
                .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .background {
                    if active {
                        Capsule()
                            .fill(Color.white)
                            .matchedGeometryEffect(id: "mission_seg", in: missionNS)
                    }
                }
        }
        .buttonStyle(.plain)
    }

    private let radarStreamPills: [(String, String)] = [
        ("all", "All"),
        ("hiring_post", "Hiring"),
        ("new_company", "New Companies"),
        ("web3_builder", "Web3"),
        ("linktree_brand", "Bio / Ads"),
        ("indie_mvp", "Startups"),
    ]

    private func radarBadge(for item: RadarOpportunityItem) -> (text: String, color: Color, filled: Bool) {
        let sig = (item.signalType ?? "hiring_post").lowercased()
        let cat = (item.category ?? "WEB").uppercased()
        switch sig {
        case "new_company":
            return ("🏢 NEW CO", ProspectraPalette.emerald, false)
        case "web3_builder":
            return ("⛓️ WEB3", ProspectraPalette.ice, false)
        case "linktree_brand":
            return ("🔗 BIO-ONLY", ProspectraPalette.amber, false)
        case "indie_mvp":
            return ("🚀 STARTUP MVP", .white, false)
        default:
            return (cat == "MOBILE APP" ? "📱 MOBILE APP" : "🌐 WEB", .white, cat == "MOBILE APP")
        }
    }

    @ViewBuilder
    private func radarList(_ items: [RadarOpportunityItem]) -> some View {
        let filtered = radarSignalFilter == "all"
            ? items
            : items.filter { ($0.signalType ?? "hiring_post").lowercased() == radarSignalFilter }

        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 7) {
                ForEach(radarStreamPills, id: \.0) { key, label in
                    let active = radarSignalFilter == key
                    let cnt = key == "all"
                        ? items.count
                        : items.filter { ($0.signalType ?? "hiring_post").lowercased() == key }.count
                    Button {
                        Haptics.tap()
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.82)) {
                            radarSignalFilter = key
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(label)
                            if cnt > 0 {
                                Text("\(cnt)")
                                    .font(.system(size: 10, weight: .bold, design: .rounded))
                                    .foregroundStyle(active ? Color.black.opacity(0.7) : ProspectraPalette.textMuted)
                            }
                        }
                        .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6.5)
                        .background(Capsule().fill(active ? Color.white : ProspectraPalette.surface))
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.bottom, 2)
        }

        if filtered.isEmpty {
            VStack(spacing: 12) {
                OrbitalRadarRing(size: 48, color: ProspectraPalette.ice)
                Text(items.isEmpty ? "No Global Radar Leads Cached Yet" : "No Items in This Stream Yet")
                    .font(.system(size: 16, weight: .bold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text("Tap Scan to hunt live Hiring posts, Worldwide Newly-Registered Companies without websites, Web3 Hackathon Builders, Linktree/Bio-Only Brands, and Startup MVPs.")
                    .font(.system(size: 13))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .multilineTextAlignment(.center)
                Button("Scan Worldwide Radar Now") { scanRadarNow() }
                    .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                    .foregroundStyle(Color.black)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 10)
                    .background(Capsule().fill(Color.white))
            }
            .frame(maxWidth: .infinity)
            .designerCard(radius: 22, padding: 24)
        } else {
            ForEach(Array(filtered.enumerated()), id: \.element.id) { idx, item in
                let badge = radarBadge(for: item)
                let sig = (item.signalType ?? "hiring_post").lowercased()
                let showEmailBtn = (item.contactEmail?.isEmpty == false) || (sig != "web3_builder" && sig != "linktree_brand")
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 6) {
                        PillTag(
                            text: badge.text,
                            color: badge.color,
                            filled: badge.filled
                        )
                        PillTag(text: item.source, color: ProspectraPalette.ice)
                        if let cc = item.countryCode, !cc.isEmpty, cc != "GLOBAL" {
                            PillTag(text: cc, color: .white)
                        }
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

                    if let fn = item.founderName, !fn.isEmpty {
                        Text("Founder / Director: \(fn)")
                            .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(ProspectraPalette.emerald)
                    }

                    if !item.snippet.isEmpty {
                        Text(item.snippet)
                            .font(.system(size: 12.5))
                            .foregroundStyle(ProspectraPalette.textSecondary)
                            .lineLimit(3)
                    }

                    if let ch = item.preferredChannel, !ch.isEmpty {
                        HStack(spacing: 4) {
                            Image(systemName: "bolt.horizontal.circle.fill")
                                .font(.system(size: 10.5))
                            Text("Best channel: \(ch)")
                                .font(.system(size: 11, weight: .medium, design: .rounded))
                        }
                        .foregroundStyle(ProspectraPalette.textMuted)
                    }

                    HStack(spacing: 8) {
                        if showEmailBtn {
                            Button {
                                Haptics.tap()
                                quickEmailDraft = QuickEmailDraft(
                                    leadId: nil,
                                    businessName: item.source,
                                    initialTo: item.contactEmail ?? "",
                                    initialSubject: "Re: \(item.title.prefix(60))",
                                    initialBody: item.suggestedPitch
                                )
                            } label: {
                                Label("Send Email", systemImage: "paperplane.fill")
                                    .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(Color.black)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                    .metallicShimmer()
                            }
                            .buttonStyle(TactileButtonStyle())
                        }

                        Button {
                            UIPasteboard.general.string = item.suggestedPitch
                            Haptics.success()
                            showToast("Pitch copied! Opening link…")
                            if let url = URL(string: item.url) { openURL(url) }
                            Task { try? await api.markRadarStatus(id: item.id, status: "replied") }
                        } label: {
                            Label("Copy Pitch & Open", systemImage: "arrow.up.right.square")
                                .font(.system(size: 12, weight: .semibold, design: .rounded))
                                .foregroundStyle(showEmailBtn ? .white : Color.black)
                                .frame(maxWidth: showEmailBtn ? nil : .infinity)
                                .padding(.horizontal, 13)
                                .padding(.vertical, 10)
                                .background {
                                    if !showEmailBtn {
                                        Capsule().fill(ProspectraPalette.modernGreenGradient)
                                    }
                                }
                                .modifier(_OptionalGlassCapsule(enabled: showEmailBtn))
                        }
                        .buttonStyle(TactileButtonStyle())
                    }
                }
                .designerCard(radius: 20, padding: 15)
                .staggerEntrance(index: min(idx, 6))
                .creativeScrollMotion()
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
            ForEach(Array(items.enumerated()), id: \.element.id) { idx, item in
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
                        Button {
                            Haptics.tap()
                            quickEmailDraft = QuickEmailDraft(
                                leadId: item.leadId,
                                businessName: item.businessName,
                                initialTo: item.primaryEmail ?? "",
                                initialSubject: "Quick note for \(item.businessName)",
                                initialBody: item.message
                            )
                        } label: {
                            Label("Email", systemImage: "paperplane.fill")
                                .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                .foregroundStyle(Color.black)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 10)
                                .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                .metallicShimmer()
                        }
                        .buttonStyle(TactileButtonStyle())

                        if let waStr = item.whatsappSendUrl, let url = URL(string: waStr) {
                            Button {
                                Haptics.success()
                                openURL(url)
                            } label: {
                                Label("WhatsApp", systemImage: "message.fill")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 10)
                                    .liquidGlassCapsule(interactive: true)
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                        if let auditURL = URL(string: item.auditUrl + "?preview=true") {
                            Button {
                                Haptics.tap()
                                openURL(auditURL)
                            } label: {
                                Text("Audit")
                                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.modernGreen)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 10)
                                    .background(Capsule().fill(ProspectraPalette.modernGreen.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                    }
                }
                .designerCard(radius: 20, padding: 15)
                .staggerEntrance(index: min(idx, 6))
                .creativeScrollMotion()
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
            ForEach(Array(items.enumerated()), id: \.element.id) { idx, item in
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

                    HStack(spacing: 8) {
                        Button {
                            Haptics.tap()
                            quickEmailDraft = QuickEmailDraft(
                                leadId: item.leadId,
                                businessName: item.businessName,
                                initialTo: item.primaryEmail ?? "",
                                initialSubject: "Quick idea for \(item.businessName)",
                                initialBody: item.message
                            )
                        } label: {
                            Label("Send Email", systemImage: "paperplane.fill")
                                .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                .foregroundStyle(Color.black)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 10)
                                .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                .metallicShimmer()
                        }
                        .buttonStyle(TactileButtonStyle())

                        Button {
                            UIPasteboard.general.string = item.message
                            Haptics.success()
                            showToast("Message + Audit link copied!")
                            if let s = item.actionUrl, let url = URL(string: s) { openURL(url) }
                        } label: {
                            Label("Copy & Open", systemImage: "arrow.up.right.square")
                                .font(.system(size: 12, weight: .semibold, design: .rounded))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 13)
                                .padding(.vertical, 10)
                                .liquidGlassCapsule(interactive: true)
                        }
                        .buttonStyle(TactileButtonStyle())
                    }
                }
                .designerCard(radius: 20, padding: 15)
                .staggerEntrance(index: min(idx, 6))
                .creativeScrollMotion()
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
            showToast("Worldwide radar refreshed!")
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

private struct _OptionalGlassCapsule: ViewModifier {
    let enabled: Bool
    func body(content: Content) -> some View {
        if enabled {
            content.liquidGlassCapsule(interactive: true)
        } else {
            content
        }
    }
}
