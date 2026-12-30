import SwiftUI

struct QueueView: View {
    @EnvironmentObject var api: APIClient
    @State private var drafts: [DraftSequenceItem] = []
    @State private var stateFilter: String = "draft" // "draft", "approved", "" (All Mails)
    @State private var isLoading = true
    @State private var viewMode: Int = 0 // 0 = Swipe Deck, 1 = List
    @State private var selectMode = false
    @State private var checkedIds: Set<Int> = []
    @State private var editingDraft: DraftSequenceItem?
    @State private var statusBanner: String?
    @State private var errorMessage: String?
    @State private var approveBurst = 0
    @State private var sendFlight = 0
    @State private var pulseApprove = false
    @State private var topDragRatio: CGFloat = 0
    @State private var activeStepIndex: Int = 0
    @State private var approvedReadyCount: Int = 0
    @Namespace private var queueNS
    @Namespace private var stateNS

    private let queueSyncTimer = Timer.publish(every: 20, on: .main, in: .common).autoconnect()

    private let stateTabs: [(String, String)] = [
        ("draft", "Waiting"),
        ("approved", "Approved"),
        ("delivered", "Delivered"),
        ("bounced", "Bounced"),
        ("", "All")
    ]

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 12) {
                    headerBar
                    stateFilterBar

                    if isLoading && drafts.isEmpty {
                        LuxuryPreloaderView()
                        Spacer()
                    } else if let errorMessage, drafts.isEmpty {
                        VStack(spacing: 12) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 28))
                                .foregroundStyle(ProspectraPalette.amber)
                            Text("Couldn't Load Queue")
                                .font(.system(size: 17, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                            Text(errorMessage)
                                .font(.system(size: 12.5))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .multilineTextAlignment(.center)
                            Button("Retry") {
                                Task { await loadDrafts() }
                            }
                            .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(Color.black)
                            .padding(.horizontal, 22)
                            .padding(.vertical, 10)
                            .background(Capsule().fill(Color.white))
                        }
                        .frame(maxWidth: .infinity)
                        .designerCard(radius: 24, padding: 26)
                        .padding(.horizontal, 18)
                        Spacer()
                    } else if drafts.isEmpty {
                        emptyQueueState
                            .padding(.horizontal, 18)
                        Spacer()
                    } else if viewMode == 0 && !selectMode && stateFilter == "draft" {
                        swipeDeckView
                    } else {
                        listQueueView
                    }
                }
                .padding(.top, 10)

                // Floating Liquid Glass Bulk Action Bar when mails are checked!
                if selectMode && !checkedIds.isEmpty {
                    VStack {
                        Spacer()
                        FloatingBulkActionBar(
                            count: checkedIds.count,
                            showApprove: stateFilter == "draft",
                            onApprove: { bulkApproveChecked() },
                            onSuppress: { bulkSuppressChecked() },
                            onDelete: { bulkDeleteChecked() },
                            onCancel: {
                                Haptics.tap()
                                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                                    checkedIds.removeAll()
                                    selectMode = false
                                }
                            }
                        )
                        .padding(.bottom, 86)
                    }
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }

                SparkleBurstOverlay(trigger: approveBurst)
                PaperplaneFlightOverlay(trigger: sendFlight)
            }
            .navigationBarHidden(true)
            .overlay(alignment: .top) {
                if let statusBanner {
                    HStack(spacing: 8) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(ProspectraPalette.emerald)
                        Text(statusBanner)
                            .font(.system(size: 13, weight: .semibold, design: .rounded))
                            .foregroundStyle(.white)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .liquidGlassCapsule(interactive: false)
                    .padding(.top, 8)
                    .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .sheet(item: $editingDraft) { draft in
                DraftEditorSheet(draft: draft) {
                    Task { await loadDrafts() }
                }
            }
        }
        .task { await loadDrafts() }
        .onReceive(queueSyncTimer) { _ in
            guard !selectMode else { return }
            Task { await loadDrafts() }
        }
    }

    // MARK: - Header with Check/Select & Deck/List Toggles

    private var headerBar: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Outreach Queue")
                    .font(.system(size: 24, weight: .bold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text(
                    selectMode
                        ? "\(checkedIds.count) mail(s) checked"
                        : (drafts.isEmpty ? "All caught up" : "\(drafts.count) sequence(s) in view")
                )
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(selectMode ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                .contentTransition(.numericText())
                .animation(.spring(response: 0.35, dampingFraction: 0.8), value: drafts.count)
                .animation(.spring(response: 0.35, dampingFraction: 0.8), value: checkedIds.count)
            }

            Spacer()

            if !drafts.isEmpty {
                // Select / Select All toggle button
                Button {
                    Haptics.tap()
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.78)) {
                        if !selectMode {
                            selectMode = true
                            viewMode = 1
                        } else if checkedIds.count < drafts.count {
                            checkedIds = Set(drafts.map(\.id))
                        } else {
                            checkedIds.removeAll()
                            selectMode = false
                        }
                    }
                } label: {
                    Text(!selectMode ? "Select" : (checkedIds.count < drafts.count ? "All" : "Done"))
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                        .foregroundStyle(selectMode ? Color.black : .white)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(
                            Capsule()
                                .fill(selectMode ? ProspectraPalette.emerald : ProspectraPalette.surfaceHigh)
                        )
                }
                .buttonStyle(TactileButtonStyle())
            }

            if !selectMode && stateFilter == "draft" {
                HStack(spacing: 3) {
                    toggleBtn(icon: "rectangle.stack.fill", active: viewMode == 0) {
                        Haptics.tap()
                        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { viewMode = 0 }
                    }
                    toggleBtn(icon: "list.bullet", active: viewMode == 1) {
                        Haptics.tap()
                        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { viewMode = 1 }
                    }
                }
                .padding(3)
                .background(Capsule().fill(ProspectraPalette.surfaceHigh))
            }
        }
        .padding(.horizontal, 18)
    }

    private var stateFilterBar: some View {
        HStack(spacing: 6) {
            ForEach(stateTabs, id: \.0) { key, title in
                let active = stateFilter == key
                Button {
                    guard stateFilter != key else { return }
                    Haptics.tap()
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.78)) {
                        stateFilter = key
                        checkedIds.removeAll()
                        if key != "draft" { viewMode = 1 }
                    }
                    Task { await loadDrafts() }
                } label: {
                    Text(title)
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                        .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 7)
                        .background {
                            if active {
                                Capsule()
                                    .fill(Color.white)
                                    .matchedGeometryEffect(id: "queue_state_pill", in: stateNS)
                            }
                        }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(3)
        .background(Capsule().fill(ProspectraPalette.surface))
        .padding(.horizontal, 18)
    }

    private func toggleBtn(icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                .frame(width: 34, height: 28)
                .background {
                    if active {
                        Capsule()
                            .fill(Color.white)
                            .matchedGeometryEffect(id: "queue_view_pill", in: queueNS)
                    }
                }
        }
        .buttonStyle(.plain)
    }

    // MARK: - Tinder / Bumble Swipeable Deck

    private var swipeDeckView: some View {
        VStack(spacing: 16) {
            ZStack {
                ForEach(Array(drafts.prefix(3).enumerated()).reversed(), id: \.element.id) { idx, draft in
                    let lift = idx == 1 ? min(topDragRatio, 1.0) : (idx == 2 ? min(topDragRatio * 0.6, 1.0) : 0)
                    let baseScale: CGFloat = idx == 0 ? 1.0 : (idx == 1 ? 0.94 : 0.88)
                    let liveScale: CGFloat = baseScale + (idx > 0 ? 0.06 * lift : 0)
                    let baseOffset: CGFloat = CGFloat(idx) * 16
                    let liveOffset: CGFloat = baseOffset - (idx > 0 ? 16 * lift : 0)

                    SwipeableDraftCard(
                        draft: draft,
                        isTop: idx == 0,
                        dragRatio: $topDragRatio,
                        selectedStep: idx == 0 ? $activeStepIndex : .constant(0),
                        onApprove: { approve(draft) },
                        onDiscard: { discard(draft, deletePermanently: true) },
                        onEdit: { editingDraft = draft }
                    )
                    .scaleEffect(liveScale)
                    .rotation3DEffect(
                        .degrees(idx == 0 ? 0 : Double(idx) * -3.0 * Double(1.0 - lift)),
                        axis: (x: 1, y: 0, z: 0),
                        perspective: 0.7
                    )
                    .offset(y: liveOffset)
                    .opacity(idx == 0 ? 1.0 : (idx == 1 ? (0.76 + 0.24 * Double(lift)) : 0.46))
                    .allowsHitTesting(idx == 0)
                    .animation(.spring(response: 0.36, dampingFraction: 0.72), value: drafts.map(\.id))
                }
            }
            .padding(.horizontal, 18)
            .frame(maxHeight: .infinity)

            // Big Circular Tactile Action Bar (Delete · Suppress · Edit · Rewrite · Approve)
            if let top = drafts.first {
                HStack(spacing: 16) {
                    circleActionButton(
                        icon: "trash.fill",
                        color: ProspectraPalette.coral,
                        size: 52
                    ) {
                        discard(top, deletePermanently: true)
                    }

                    circleActionButton(
                        icon: "hand.raised.slash.fill",
                        color: ProspectraPalette.amber,
                        size: 46
                    ) {
                        suppressSingle(top)
                    }

                    circleActionButton(
                        icon: "pencil",
                        color: .white,
                        size: 46
                    ) {
                        Haptics.tap()
                        editingDraft = top
                    }

                    circleActionButton(
                        icon: "arrow.clockwise",
                        color: ProspectraPalette.ice,
                        size: 46
                    ) {
                        regenerate(top)
                    }

                    circleActionButton(
                        icon: "checkmark",
                        color: ProspectraPalette.emerald,
                        size: 54,
                        filled: true
                    ) {
                        approve(top)
                    }
                    .scaleEffect(pulseApprove ? 1.06 : 1.0)
                    .onAppear {
                        withAnimation(.easeInOut(duration: 1.5).repeatForever(autoreverses: true)) {
                            pulseApprove = true
                        }
                    }
                }
                .padding(.bottom, 96)
            }
        }
    }

    private func circleActionButton(
        icon: String,
        color: Color,
        size: CGFloat,
        filled: Bool = false,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            ZStack {
                Circle()
                    .fill(filled ? color : ProspectraPalette.surface)
                    .overlay(
                        Circle()
                            .strokeBorder(color.opacity(filled ? 0 : 0.4), lineWidth: 1.3)
                    )
                    .shadow(color: color.opacity(filled ? 0.4 : 0.12), radius: 12, x: 0, y: 6)

                Image(systemName: icon)
                    .font(.system(size: size * 0.35, weight: .bold))
                    .foregroundStyle(filled ? Color.black : color)
                    .symbolEffect(.bounce, value: approveBurst)
            }
            .frame(width: size, height: size)
        }
        .buttonStyle(TactileButtonStyle(scale: 0.9))
    }

    // MARK: - List Mode with Check-to-Delete & Check-to-Suppress

    private var listQueueView: some View {
        ScrollView(showsIndicators: false) {
            LazyVStack(spacing: 12) {
                ForEach(Array(drafts.enumerated()), id: \.element.id) { idx, draft in
                    let msg = draft.messages.first
                    let isChecked = checkedIds.contains(draft.id)

                    SwipeActionsRow(
                        onDelete: { discard(draft, deletePermanently: true) },
                        onSuppress: { suppressSingle(draft) }
                    ) {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 12) {
                                if selectMode {
                                    Button {
                                        toggleCheck(draft.id)
                                    } label: {
                                        AnimatedCheckCircle(checked: isChecked)
                                    }
                                    .buttonStyle(.plain)
                                }

                                BrandAvatarView(name: draft.businessName, size: 42)

                                VStack(alignment: .leading, spacing: 2) {
                                    Text(draft.businessName)
                                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(ProspectraPalette.textPrimary)
                                    Text("\(draft.city)  ·  \(draft.recipientEmail ?? "No email")")
                                        .font(.system(size: 12, weight: .medium))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                        .lineLimit(1)
                                    HStack(spacing: 6) {
                                        if let lang = draft.detectedLanguage, !lang.isEmpty {
                                            Menu {
                                                ForEach(LocalTimeHelper.supportedLanguages, id: \.code) { opt in
                                                    Button(opt.label) {
                                                        switchDraftLanguage(draft, to: opt.code)
                                                    }
                                                }
                                            } label: {
                                                HStack(spacing: 2) {
                                                    Text(lang.prefix(2).uppercased())
                                                    Image(systemName: "chevron.down")
                                                        .font(.system(size: 7.5, weight: .bold))
                                                }
                                                .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(Color.white.opacity(0.12)))
                                            }
                                        }
                                        if let tz = LocalTimeHelper.badge(for: draft.timezone) {
                                            Text(tz.text)
                                                .font(.system(size: 10, weight: .semibold))
                                                .foregroundStyle(tz.isOpen ? ProspectraPalette.emerald : ProspectraPalette.textMuted)
                                        }
                                    }
                                }
                                Spacer()
                                let dStatus = (draft.deliveryStatus ?? draft.state).lowercased()
                                PillTag(
                                    text: dStatus.uppercased(),
                                    color: dStatus == "bounced" ? ProspectraPalette.coral : (dStatus == "draft" ? ProspectraPalette.amber : ProspectraPalette.emerald)
                                )
                            }
                            .contentShape(Rectangle())
                            .onTapGesture {
                                if selectMode {
                                    toggleCheck(draft.id)
                                } else {
                                    Haptics.tap()
                                    editingDraft = draft
                                }
                            }

                            if let bErr = draft.bounceError, !bErr.isEmpty {
                                HStack(spacing: 6) {
                                    Image(systemName: "exclamationmark.octagon.fill")
                                        .font(.system(size: 11))
                                        .foregroundStyle(ProspectraPalette.coral)
                                    Text(bErr)
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(ProspectraPalette.coral)
                                        .lineLimit(2)
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(RoundedRectangle(cornerRadius: 10).fill(ProspectraPalette.coral.opacity(0.12)))
                            }

                            if let msg {
                            Text(msg.subject)
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(msg.body)
                                .font(.system(size: 12.5))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .lineLimit(3)
                        }

                        if !selectMode {
                            HStack(spacing: 8) {
                                if draft.state == "draft" {
                                    Button {
                                        approve(draft)
                                    } label: {
                                        Label("Approve", systemImage: "checkmark")
                                            .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                            .foregroundStyle(Color.black)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 9)
                                            .background(Capsule().fill(ProspectraPalette.emerald))
                                    }
                                    .buttonStyle(TactileButtonStyle())
                                } else if draft.state == "approved" {
                                    Button {
                                        sendNow(draft)
                                    } label: {
                                        Label("Send Now", systemImage: "paperplane.fill")
                                            .font(.system(size: 12.5, weight: .bold, design: .rounded))
                                            .foregroundStyle(Color.black)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 9)
                                            .background(Capsule().fill(Color.white))
                                    }
                                    .buttonStyle(TactileButtonStyle())
                                }

                                Button {
                                    Haptics.tap()
                                    editingDraft = draft
                                } label: {
                                    Text("Edit")
                                        .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                        .foregroundStyle(ProspectraPalette.textPrimary)
                                        .padding(.horizontal, 14)
                                        .padding(.vertical, 9)
                                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                                }
                                .buttonStyle(TactileButtonStyle())

                                Button {
                                    suppressSingle(draft)
                                } label: {
                                    Label("Suppress", systemImage: "hand.raised.slash.fill")
                                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                                        .foregroundStyle(ProspectraPalette.amber)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 9)
                                        .background(Capsule().fill(ProspectraPalette.amber.opacity(0.14)))
                                }
                                .buttonStyle(TactileButtonStyle())

                                Button {
                                    discard(draft, deletePermanently: true)
                                } label: {
                                    Image(systemName: "trash.fill")
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(ProspectraPalette.coral)
                                        .padding(9)
                                        .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                                }
                                .buttonStyle(TactileButtonStyle())
                                }
                            }
                        }
                        .designerCard(radius: 22, padding: 16)
                        .overlay(
                            RoundedRectangle(cornerRadius: 22, style: .continuous)
                                .strokeBorder(isChecked ? ProspectraPalette.emerald.opacity(0.7) : .clear, lineWidth: 1.4)
                        )
                    }
                    .staggerEntrance(index: min(idx, 6))
                    .creativeScrollMotion()
                }
            }
            .padding(.horizontal, 18)
            .padding(.bottom, selectMode && !checkedIds.isEmpty ? 156 : 104)
        }
        .refreshable {
            Haptics.tap()
            await loadDrafts()
        }
    }

    private var emptyQueueState: some View {
        VStack(spacing: 14) {
            ZStack {
                RadarRippleRings(color: ProspectraPalette.emerald, size: 52)
                Circle()
                    .fill(Color.white.opacity(0.08))
                    .frame(width: 64, height: 64)
                Image(systemName: "checkmark.seal.fill")
                    .font(.system(size: 28))
                    .foregroundStyle(ProspectraPalette.emerald)
                    .floatingIcon(amplitude: 2.2, duration: 2.1)
            }
            Text(
                stateFilter == "draft" && approvedReadyCount > 0
                    ? "All Clean Drafts Auto-Approved"
                    : "No Mails in This View"
            )
            .font(.system(size: 18, weight: .bold, design: .rounded))
            .foregroundStyle(ProspectraPalette.textPrimary)

            Text(
                stateFilter == "draft" && approvedReadyCount > 0
                    ? "Autopilot already approved \(approvedReadyCount) personalized outreach sequence(s) queued for automatic Gmail delivery."
                    : "Autopilot is actively discovering and drafting new personalized web & mobile app outreach in the background."
            )
            .font(.system(size: 13.5))
            .foregroundStyle(ProspectraPalette.textSecondary)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 14)

            HStack(spacing: 10) {
                if stateFilter == "draft" && approvedReadyCount > 0 {
                    Button {
                        Haptics.impact()
                        withAnimation(.spring(response: 0.34, dampingFraction: 0.72)) {
                            stateFilter = "approved"
                            viewMode = 1
                        }
                        Task { await loadDrafts() }
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "tray.full.fill")
                                .font(.system(size: 12, weight: .bold))
                            Text("View \(approvedReadyCount) Approved")
                                .font(.system(size: 13.5, weight: .bold, design: .rounded))
                        }
                        .foregroundStyle(Color.black)
                        .padding(.horizontal, 18)
                        .padding(.vertical, 10)
                        .background(Capsule().fill(Color.white))
                        .metallicShimmer()
                    }
                    .buttonStyle(TactileButtonStyle())
                }

                Button {
                    Haptics.tap()
                    Task { await loadDrafts() }
                } label: {
                    Text("Refresh")
                        .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(stateFilter == "draft" && approvedReadyCount > 0 ? .white : Color.black)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 10)
                        .background(
                            Capsule().fill(
                                stateFilter == "draft" && approvedReadyCount > 0
                                    ? ProspectraPalette.surfaceHigh
                                    : Color.white
                            )
                        )
                }
                .buttonStyle(TactileButtonStyle())
            }
            .padding(.top, 4)
        }
        .frame(maxWidth: .infinity)
        .designerCard(radius: 26, padding: 30)
        .overlay {
            AnimatedBorderBeam(cornerRadius: 26, color: ProspectraPalette.modernGreen, initialAngle: 45, duration: 6.5)
        }
    }

    // MARK: - Actions

    private func toggleCheck(_ id: Int) {
        Haptics.tick()
        withAnimation(.spring(response: 0.25, dampingFraction: 0.72)) {
            if checkedIds.contains(id) {
                checkedIds.remove(id)
            } else {
                checkedIds.insert(id)
            }
        }
    }

    private func loadDrafts() async {
        isLoading = drafts.isEmpty
        errorMessage = nil
        do {
            let list = try await api.fetchDrafts(state: stateFilter, limit: 60)
            var approvedCount = self.approvedReadyCount
            if stateFilter == "draft" && list.isEmpty {
                if let appList = try? await api.fetchDrafts(state: "approved", limit: 60) {
                    approvedCount = appList.count
                }
            }
            withAnimation(.spring(response: 0.38, dampingFraction: 0.80)) {
                self.drafts = list
                self.approvedReadyCount = approvedCount
                self.checkedIds = self.checkedIds.intersection(Set(list.map(\.id)))
                self.activeStepIndex = 0
            }
        } catch {
            if drafts.isEmpty {
                errorMessage = error.localizedDescription
            }
        }
        isLoading = false
    }

    private func sendNow(_ draft: DraftSequenceItem) {
        Haptics.send()
        approveBurst += 1
        sendFlight += 1
        withAnimation(.spring(response: 0.34, dampingFraction: 0.78)) {
            drafts.removeAll { $0.id == draft.id }
        }
        showBanner("Sending \(draft.businessName)…")
        Task {
            do {
                try await api.sendSequenceNow(id: draft.sequenceId)
                showBanner("Queued/Sent \(draft.businessName) ✓")
                _ = try? await api.fetchOverview()
                await loadDrafts()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func approve(_ draft: DraftSequenceItem) {
        Haptics.success()
        approveBurst += 1
        withAnimation(.spring(response: 0.34, dampingFraction: 0.78)) {
            drafts.removeAll { $0.id == draft.id }
        }
        showBanner("Approved \(draft.businessName) ✓")
        Task {
            do {
                try await api.approveSequence(id: draft.sequenceId)
                _ = try? await api.fetchOverview()
                await loadDrafts()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func discard(_ draft: DraftSequenceItem, deletePermanently: Bool = true) {
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            drafts.removeAll { $0.id == draft.id }
            checkedIds.remove(draft.id)
        }
        showBanner("Deleted \(draft.businessName)")
        Task {
            do {
                try await api.bulkDiscardSequences(ids: [draft.sequenceId], deletePermanently: deletePermanently)
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func suppressSingle(_ draft: DraftSequenceItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            drafts.removeAll { $0.id == draft.id }
            checkedIds.remove(draft.id)
        }
        showBanner("Suppressed \(draft.businessName)")
        Task {
            do {
                try await api.bulkSuppressSequences(drafts: [draft])
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func bulkApproveChecked() {
        let selected = drafts.filter { checkedIds.contains($0.id) }
        let seqIds = selected.map(\.sequenceId)
        guard !seqIds.isEmpty else { return }
        Haptics.success()
        approveBurst += 1
        withAnimation(.spring(response: 0.34, dampingFraction: 0.8)) {
            drafts.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        showBanner("Approved \(seqIds.count) mail(s) ✓")
        Task {
            do {
                try await api.bulkApproveSequences(ids: seqIds)
                _ = try? await api.fetchOverview()
                await loadDrafts()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func bulkDeleteChecked() {
        let selected = drafts.filter { checkedIds.contains($0.id) }
        let seqIds = selected.map(\.sequenceId)
        guard !seqIds.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.34, dampingFraction: 0.8)) {
            drafts.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        showBanner("Deleted \(seqIds.count) mail(s)")
        Task {
            do {
                try await api.bulkDiscardSequences(ids: seqIds, deletePermanently: true)
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func bulkSuppressChecked() {
        let selected = drafts.filter { checkedIds.contains($0.id) }
        guard !selected.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.34, dampingFraction: 0.8)) {
            drafts.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        Task {
            do {
                try await api.bulkSuppressSequences(drafts: selected)
                showBanner("Suppressed \(selected.count) prospect(s)")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
                await loadDrafts()
            }
        }
    }

    private func switchDraftLanguage(_ draft: DraftSequenceItem, to code: String) {
        Haptics.impact()
        showBanner("Switching to \(code.uppercased()) & rewriting…")
        Task {
            do {
                let res = try await api.setLeadLanguage(leadId: draft.leadId, languageCode: code, regenerate: true)
                Haptics.success()
                showBanner("Rewritten in \(res.languageName) ✓")
                await loadDrafts()
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
            }
        }
    }

    private func regenerate(_ draft: DraftSequenceItem) {
        Haptics.impact()
        showBanner("Rewriting with AI…")
        Task {
            do {
                try await api.regenerateLeadDrafts(leadId: draft.leadId)
                await loadDrafts()
                showBanner("Draft refreshed")
            } catch {
                Haptics.error()
                showBanner(error.localizedDescription)
            }
        }
    }

    private func showBanner(_ text: String) {
        withAnimation(.spring(response: 0.28, dampingFraction: 0.8)) {
            statusBanner = text
        }
        Task {
            try? await Task.sleep(nanoseconds: 1_900_000_000)
            withAnimation { statusBanner = nil }
        }
    }
}

// MARK: - Draggable Editorial Swipe Card

private struct SwipeableDraftCard: View {
    let draft: DraftSequenceItem
    let isTop: Bool
    @Binding var dragRatio: CGFloat
    @Binding var selectedStep: Int
    let onApprove: () -> Void
    let onDiscard: () -> Void
    let onEdit: () -> Void

    @State private var offset: CGSize = .zero
    @State private var copiedEmail = false
    @Environment(\.openURL) private var openURL
    @Namespace private var stepNS

    private var dragProgress: Double {
        min(max(Double(offset.width) / 110.0, -1.0), 1.0)
    }

    var body: some View {
        let msgs = draft.messages
        let safeIdx = min(max(selectedStep, 0), max(msgs.count - 1, 0))
        let msg = msgs.isEmpty ? nil : msgs[safeIdx]

        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                BrandAvatarView(name: draft.businessName, size: 46)
                VStack(alignment: .leading, spacing: 3) {
                    Text(draft.businessName)
                        .font(.system(size: 17, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .lineLimit(1)
                    Text("\(draft.city)\(draft.countryCode.map { ", \($0)" } ?? "")")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }
                Spacer()
                if let score = draft.needScore ?? msg?.qualityScore {
                    MiniScoreRing(score: score)
                }
            }

            // Tappable Email (Copy) + Tappable Website (Safari / Share) + Situation Pills
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 7) {
                    if let email = draft.recipientEmail, !email.isEmpty {
                        Button {
                            UIPasteboard.general.string = email
                            Haptics.success()
                            withAnimation(.spring(response: 0.26, dampingFraction: 0.7)) {
                                copiedEmail = true
                            }
                            Task {
                                try? await Task.sleep(nanoseconds: 1_600_000_000)
                                withAnimation { copiedEmail = false }
                            }
                        } label: {
                            Label(copiedEmail ? "Copied!" : email, systemImage: copiedEmail ? "checkmark" : "doc.on.doc")
                                .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                .foregroundStyle(copiedEmail ? Color.black : ProspectraPalette.ice)
                                .padding(.horizontal, 9)
                                .padding(.vertical, 4.5)
                                .background(
                                    Capsule()
                                        .fill(copiedEmail ? ProspectraPalette.emerald : ProspectraPalette.ice.opacity(0.14))
                                )
                        }
                        .buttonStyle(.plain)
                    }
                    if let rawSite = draft.websiteUrl, !rawSite.isEmpty,
                       let siteURL = URL(string: rawSite.lowercased().hasPrefix("http") ? rawSite : "https://\(rawSite)") {
                        Button {
                            Haptics.tap()
                            openURL(siteURL)
                        } label: {
                            Label(siteURL.host ?? "Safari", systemImage: "safari.fill")
                                .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.modernGreenMint)
                                .padding(.horizontal, 9)
                                .padding(.vertical, 4.5)
                                .background(Capsule().fill(ProspectraPalette.modernGreen.opacity(0.14)))
                        }
                        .buttonStyle(.plain)

                        ShareLink(item: siteURL) {
                            Image(systemName: "square.and.arrow.up")
                                .font(.system(size: 10.5, weight: .bold))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4.5)
                                .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                        }
                    }
                    if let sit = draft.situationLabel, !sit.isEmpty {
                        PillTag(text: sit, color: ProspectraPalette.emerald)
                    }
                    if draft.hotOpener == true || (draft.emailOpens ?? 0) > 0 {
                        PillTag(text: "🔥 \(draft.emailOpens ?? 1) opens", color: ProspectraPalette.coral)
                    }
                }
            }

            // Animated 3-Step Sequence Switcher (Step 1 · Step 2 · Step 3)
            if msgs.count > 1 {
                HStack(spacing: 4) {
                    ForEach(Array(msgs.enumerated()), id: \.element.id) { sIdx, m in
                        let active = safeIdx == sIdx
                        Button {
                            Haptics.tick()
                            withAnimation(.spring(response: 0.3, dampingFraction: 0.76)) {
                                selectedStep = sIdx
                            }
                        } label: {
                            Text("Email \(m.step)")
                                .font(.system(size: 11, weight: .semibold, design: .rounded))
                                .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6)
                                .background {
                                    if active {
                                        Capsule()
                                            .fill(Color.white)
                                            .matchedGeometryEffect(id: "card_step_\(draft.id)", in: stepNS)
                                    }
                                }
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(3)
                .background(Capsule().fill(ProspectraPalette.surfaceHigh))
            }

            Divider().background(Color.white.opacity(0.07))

            if let subject = msg?.subject {
                VStack(alignment: .leading, spacing: 4) {
                    Text("SUBJECT · STEP \(msg?.step ?? 1)")
                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                        .tracking(1.2)
                        .foregroundStyle(ProspectraPalette.textMuted)
                    Text(subject)
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .id("subj_\(safeIdx)_\(draft.id)")
                        .transition(.opacity.combined(with: .move(edge: .trailing)))
                }
            }

            ScrollView(showsIndicators: false) {
                Text(msg?.body ?? "No message body available.")
                    .font(.system(size: 14.5, weight: .regular))
                    .lineSpacing(5)
                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.88))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .id("body_\(safeIdx)_\(draft.id)")
                    .transition(.opacity)
            }

            HStack {
                Label("Swipe left to delete", systemImage: "arrow.left")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textMuted)
                Spacer()
                Label("Swipe right to approve", systemImage: "arrow.right")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 28, style: .continuous)
                .fill(ProspectraPalette.surface)
                .overlay(
                    RoundedRectangle(cornerRadius: 28, style: .continuous)
                        .strokeBorder(
                            dragProgress > 0.15
                                ? ProspectraPalette.emerald.opacity(0.8)
                                : (dragProgress < -0.15 ? ProspectraPalette.coral.opacity(0.8) : ProspectraPalette.hairlineTop),
                            lineWidth: abs(dragProgress) > 0.15 ? 2 : 1
                        )
                )
                .shadow(
                    color: dragProgress > 0.15
                        ? ProspectraPalette.emerald.opacity(0.45 * dragProgress)
                        : (dragProgress < -0.15 ? ProspectraPalette.coral.opacity(0.45 * -dragProgress) : .black.opacity(0.45)),
                    radius: 26,
                    x: 0,
                    y: 12
                )
        )
        .overlay(alignment: .topLeading) {
            if dragProgress > 0.15 {
                Text("APPROVE")
                    .font(.system(size: 20, weight: .black, design: .rounded))
                    .tracking(2)
                    .foregroundStyle(ProspectraPalette.emerald)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 6)
                    .background(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(ProspectraPalette.emerald.opacity(0.16))
                            .overlay(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .strokeBorder(ProspectraPalette.emerald, lineWidth: 2)
                            )
                    )
                    .rotationEffect(.degrees(-12))
                    .padding(24)
                    .opacity(min(dragProgress * 1.4, 1))
            }
        }
        .overlay(alignment: .topTrailing) {
            if dragProgress < -0.15 {
                Text("DELETE")
                    .font(.system(size: 20, weight: .black, design: .rounded))
                    .tracking(2)
                    .foregroundStyle(ProspectraPalette.coral)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 6)
                    .background(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(ProspectraPalette.coral.opacity(0.16))
                            .overlay(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .strokeBorder(ProspectraPalette.coral, lineWidth: 2)
                            )
                    )
                    .rotationEffect(.degrees(12))
                    .padding(24)
                    .opacity(min(-dragProgress * 1.4, 1))
            }
        }
        .offset(x: offset.width, y: offset.height * 0.2)
        .rotationEffect(.degrees(Double(offset.width / 18)))
        .rotation3DEffect(
            .degrees(Double(offset.width / 28.0)),
            axis: (x: 0, y: 1, z: 0),
            perspective: 0.65
        )
        .gesture(
            DragGesture()
                .onChanged { value in
                    guard isTop else { return }
                    offset = value.translation
                    dragRatio = min(abs(value.translation.width) / 120.0, 1.0)
                }
                .onEnded { value in
                    guard isTop else { return }
                    if value.translation.width > 115 {
                        withAnimation(.easeOut(duration: 0.22)) {
                            offset = CGSize(width: 520, height: 40)
                            dragRatio = 1.0
                        }
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.16) {
                            onApprove()
                            offset = .zero
                            dragRatio = 0
                        }
                    } else if value.translation.width < -115 {
                        withAnimation(.easeOut(duration: 0.22)) {
                            offset = CGSize(width: -520, height: 40)
                            dragRatio = 1.0
                        }
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.16) {
                            onDiscard()
                            offset = .zero
                            dragRatio = 0
                        }
                    } else {
                        withAnimation(.spring(response: 0.36, dampingFraction: 0.72)) {
                            offset = .zero
                            dragRatio = 0
                        }
                    }
                }
        )
    }
}

// MARK: - Draft Editor Sheet

private struct DraftEditorSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    let draft: DraftSequenceItem
    let onSaved: () -> Void

    @State private var subject: String = ""
    @State private var bodyText: String = ""
    @State private var isSaving = false

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        HStack(spacing: 12) {
                            BrandAvatarView(name: draft.businessName, size: 40)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(draft.businessName)
                                    .font(.system(size: 16, weight: .bold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                Text(draft.recipientEmail ?? draft.city)
                                    .font(.system(size: 12.5))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                            }
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("SUBJECT")
                                .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                .tracking(1)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextField("Subject", text: $subject)
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                                .padding(14)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("MESSAGE")
                                .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                .tracking(1)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextEditor(text: $bodyText)
                                .font(.system(size: 14.5))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                                .scrollContentBackground(.hidden)
                                .frame(minHeight: 220)
                                .padding(12)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        Button {
                            saveAndApprove()
                        } label: {
                            HStack {
                                if isSaving { ProgressView().tint(.black) }
                                Text(draft.state == "draft" ? "Save & Approve" : "Save Changes")
                                    .font(.system(size: 15, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(Capsule().fill(Color.white))
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isSaving)

                        HStack(spacing: 10) {
                            Button {
                                isSaving = true
                                Task {
                                    do {
                                        try await api.bulkSuppressSequences(drafts: [draft])
                                        Haptics.warning()
                                        onSaved()
                                        dismiss()
                                    } catch {
                                        Haptics.error()
                                        isSaving = false
                                    }
                                }
                            } label: {
                                Label("Suppress Prospect", systemImage: "hand.raised.slash.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.amber)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.amber.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(isSaving)

                            Button {
                                isSaving = true
                                Task {
                                    do {
                                        try await api.bulkDiscardSequences(ids: [draft.sequenceId], deletePermanently: true)
                                        Haptics.warning()
                                        onSaved()
                                        dismiss()
                                    } catch {
                                        Haptics.error()
                                        isSaving = false
                                    }
                                }
                            } label: {
                                Label("Delete Mail", systemImage: "trash.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.coral)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.coral.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(isSaving)
                        }
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Edit Mail")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
            }
        }
        .onAppear {
            subject = draft.messages.first?.subject ?? ""
            bodyText = draft.messages.first?.body ?? ""
        }
    }

    private func saveAndApprove() {
        guard let msgId = draft.messages.first?.id else { return }
        isSaving = true
        Task {
            try? await api.editMessage(messageId: msgId, subject: subject, body: bodyText)
            if draft.state == "draft" {
                try? await api.approveSequence(id: draft.sequenceId)
            }
            Haptics.success()
            onSaved()
            dismiss()
        }
    }
}
