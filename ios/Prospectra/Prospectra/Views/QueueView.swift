import SwiftUI

struct QueueView: View {
    @EnvironmentObject var api: APIClient
    @State private var drafts: [DraftSequenceItem] = []
    @State private var isLoading = true
    @State private var viewMode: Int = 0 // 0 = Swipe Deck, 1 = List
    @State private var editingDraft: DraftSequenceItem?
    @State private var statusBanner: String?
    @State private var approveBurst = 0
    @State private var pulseApprove = false
    @State private var topDragRatio: CGFloat = 0
    @Namespace private var queueNS

    private let queueSyncTimer = Timer.publish(every: 20, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    headerBar

                    if isLoading && drafts.isEmpty {
                        VStack(spacing: 14) {
                            ShimmerCard(height: 390)
                        }
                        .padding(.horizontal, 18)
                        Spacer()
                    } else if drafts.isEmpty {
                        emptyQueueState
                            .padding(.horizontal, 18)
                        Spacer()
                    } else if viewMode == 0 {
                        swipeDeckView
                    } else {
                        listQueueView
                    }
                }
                .padding(.top, 10)

                SparkleBurstOverlay(trigger: approveBurst)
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
                    .background(
                        Capsule()
                            .fill(ProspectraPalette.surfaceHigh)
                            .overlay(Capsule().strokeBorder(ProspectraPalette.emerald.opacity(0.45), lineWidth: 1))
                            .shadow(color: .black.opacity(0.45), radius: 14, x: 0, y: 6)
                    )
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
            Task { await loadDrafts() }
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("Approval Queue")
                    .font(.system(size: 24, weight: .bold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text(drafts.isEmpty ? "All caught up" : "\(drafts.count) draft(s) ready for review")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textSecondary)
            }

            Spacer()

            // Deck vs List toggle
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
        VStack(spacing: 18) {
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
                        onApprove: { approve(draft) },
                        onDiscard: { discard(draft) },
                        onEdit: { editingDraft = draft }
                    )
                    .scaleEffect(liveScale)
                    .offset(y: liveOffset)
                    .opacity(idx == 0 ? 1.0 : (idx == 1 ? (0.76 + 0.24 * Double(lift)) : 0.46))
                    .allowsHitTesting(idx == 0)
                    .animation(.spring(response: 0.38, dampingFraction: 0.78), value: drafts.map(\.id))
                }
            }
            .padding(.horizontal, 18)
            .frame(maxHeight: .infinity)

            // Big Circular Tactile Action Bar
            if let top = drafts.first {
                HStack(spacing: 24) {
                    circleActionButton(
                        icon: "xmark",
                        color: ProspectraPalette.coral,
                        size: 58
                    ) {
                        discard(top)
                    }

                    circleActionButton(
                        icon: "pencil",
                        color: ProspectraPalette.ice,
                        size: 48
                    ) {
                        Haptics.tap()
                        editingDraft = top
                    }

                    circleActionButton(
                        icon: "arrow.clockwise",
                        color: ProspectraPalette.amber,
                        size: 48
                    ) {
                        regenerate(top)
                    }

                    circleActionButton(
                        icon: "checkmark",
                        color: ProspectraPalette.emerald,
                        size: 58,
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
                .padding(.bottom, 98) // clear FloatingCapsuleDock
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
                            .strokeBorder(color.opacity(filled ? 0 : 0.45), lineWidth: 1.5)
                    )
                    .shadow(color: color.opacity(filled ? 0.42 : 0.14), radius: 14, x: 0, y: 6)

                Image(systemName: icon)
                    .font(.system(size: size * 0.36, weight: .bold))
                    .foregroundStyle(filled ? Color.white : color)
            }
            .frame(width: size, height: size)
        }
        .buttonStyle(TactileButtonStyle(scale: 0.9))
    }

    // MARK: - Clean List Mode

    private var listQueueView: some View {
        ScrollView(showsIndicators: false) {
            LazyVStack(spacing: 12) {
                ForEach(Array(drafts.enumerated()), id: \.element.id) { idx, draft in
                    let msg = draft.messages.first
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 12) {
                            BrandAvatarView(name: draft.businessName, size: 42)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(draft.businessName)
                                    .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                Text("\(draft.city)  ·  \(draft.recipientEmail ?? "No email")")
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                                    .lineLimit(1)
                            }
                            Spacer()
                            if let score = msg?.qualityScore {
                                PillTag(text: "\(score)%", color: score >= 85 ? ProspectraPalette.emerald : ProspectraPalette.amber)
                            }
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

                        HStack(spacing: 8) {
                            Button {
                                approve(draft)
                            } label: {
                                Label("Approve", systemImage: "checkmark")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 9)
                                    .background(Capsule().fill(ProspectraPalette.emerald))
                            }
                            .buttonStyle(TactileButtonStyle())

                            Button {
                                Haptics.tap()
                                editingDraft = draft
                            } label: {
                                Text("Edit")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                    .padding(.horizontal, 16)
                                    .padding(.vertical, 9)
                                    .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                            }
                            .buttonStyle(TactileButtonStyle())

                            Button {
                                discard(draft)
                            } label: {
                                Image(systemName: "trash")
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(ProspectraPalette.coral)
                                    .padding(9)
                                    .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                    }
                    .designerCard(radius: 22, padding: 16)
                    .staggerEntrance(index: idx)
                    .creativeScrollMotion()
                }
            }
            .padding(.horizontal, 18)
            .padding(.bottom, 104)
        }
        .refreshable {
            Haptics.tap()
            await loadDrafts()
        }
    }

    private var emptyQueueState: some View {
        VStack(spacing: 14) {
            ZStack {
                Circle()
                    .fill(ProspectraPalette.cobalt.opacity(0.14))
                    .frame(width: 68, height: 68)
                Image(systemName: "checkmark.seal.fill")
                    .font(.system(size: 30))
                    .foregroundStyle(ProspectraPalette.brandGradient)
            }
            Text("Queue is Clear")
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(ProspectraPalette.textPrimary)
            Text("Autopilot is actively discovering and drafting new personalized outreach in the background.")
                .font(.system(size: 13.5))
                .foregroundStyle(ProspectraPalette.textSecondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 14)

            Button {
                Haptics.tap()
                Task { await loadDrafts() }
            } label: {
                Text("Refresh Queue")
                    .font(.system(size: 13.5, weight: .semibold, design: .rounded))
                    .foregroundStyle(Color.black)
                    .padding(.horizontal, 22)
                    .padding(.vertical, 10)
                    .background(Capsule().fill(Color.white))
            }
            .buttonStyle(TactileButtonStyle())
            .padding(.top, 4)
        }
        .frame(maxWidth: .infinity)
        .designerCard(radius: 26, padding: 30)
    }

    // MARK: - Actions

    private func loadDrafts() async {
        isLoading = drafts.isEmpty
        if let list = try? await api.fetchDrafts(state: "draft", limit: 40) {
            withAnimation(.spring(response: 0.35, dampingFraction: 0.85)) {
                self.drafts = list
            }
        }
        isLoading = false
    }

    private func approve(_ draft: DraftSequenceItem) {
        Haptics.success()
        approveBurst += 1
        withAnimation(.spring(response: 0.34, dampingFraction: 0.78)) {
            drafts.removeAll { $0.id == draft.id }
        }
        showBanner("Approved \(draft.businessName)")
        Task {
            try? await api.approveSequence(id: draft.sequenceId)
        }
    }

    private func discard(_ draft: DraftSequenceItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            drafts.removeAll { $0.id == draft.id }
        }
        showBanner("Skipped \(draft.businessName)")
        Task {
            try? await api.discardSequence(id: draft.sequenceId)
        }
    }

    private func regenerate(_ draft: DraftSequenceItem) {
        Haptics.impact()
        showBanner("Rewriting with AI...")
        Task {
            try? await api.regenerateLeadDrafts(leadId: draft.leadId)
            await loadDrafts()
            showBanner("Draft refreshed")
        }
    }

    private func showBanner(_ text: String) {
        withAnimation(.spring(response: 0.28, dampingFraction: 0.8)) {
            statusBanner = text
        }
        Task {
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            withAnimation { statusBanner = nil }
        }
    }
}

// MARK: - Draggable Editorial Swipe Card

private struct SwipeableDraftCard: View {
    let draft: DraftSequenceItem
    let isTop: Bool
    @Binding var dragRatio: CGFloat
    let onApprove: () -> Void
    let onDiscard: () -> Void
    let onEdit: () -> Void

    @State private var offset: CGSize = .zero

    private var dragProgress: Double {
        min(max(Double(offset.width) / 110.0, -1.0), 1.0)
    }

    var body: some View {
        let msg = draft.messages.first

        VStack(alignment: .leading, spacing: 14) {
            // Card Header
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
                if let score = msg?.qualityScore {
                    PillTag(text: "\(score)% AI", color: score >= 85 ? ProspectraPalette.emerald : ProspectraPalette.amber)
                }
            }

            // Recipient & Situation pills
            HStack(spacing: 8) {
                if let email = draft.recipientEmail, !email.isEmpty {
                    PillTag(text: email, color: ProspectraPalette.ice)
                }
                if let sit = draft.situationLabel, !sit.isEmpty {
                    PillTag(text: sit, color: ProspectraPalette.cobalt)
                }
            }

            Divider().background(Color.white.opacity(0.07))

            // Subject
            if let subject = msg?.subject {
                VStack(alignment: .leading, spacing: 4) {
                    Text("SUBJECT")
                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                        .tracking(1.2)
                        .foregroundStyle(ProspectraPalette.textMuted)
                    Text(subject)
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                }
            }

            // Email Body Preview (scrollable if long)
            ScrollView(showsIndicators: false) {
                Text(msg?.body ?? "No message body available.")
                    .font(.system(size: 14.5, weight: .regular))
                    .lineSpacing(5)
                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.88))
                    .frame(maxWidth: .infinity, alignment: .leading)
            }

            // Subtle swipe hint
            HStack {
                Label("Swipe left to skip", systemImage: "arrow.left")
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
                                ? ProspectraPalette.emerald.opacity(0.75)
                                : (dragProgress < -0.15 ? ProspectraPalette.coral.opacity(0.75) : ProspectraPalette.hairlineTop),
                            lineWidth: abs(dragProgress) > 0.15 ? 2 : 1
                        )
                )
                .shadow(color: .black.opacity(0.45), radius: 22, x: 0, y: 12)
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
                Text("SKIP")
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
                                .frame(minHeight: 240)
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
                                if isSaving { ProgressView().tint(.white) }
                                Text("Save & Approve")
                                    .font(.system(size: 15, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(Capsule().fill(Color.white))
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isSaving)
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Edit Draft")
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
            try? await api.approveSequence(id: draft.sequenceId)
            Haptics.success()
            onSaved()
            dismiss()
        }
    }
}
