import SwiftUI

struct InboxView: View {
    @EnvironmentObject var api: APIClient
    @State private var messages: [InboxMessageItem] = []
    @State private var activeTab: String = "replies" // replies | followups
    @State private var followups: [FollowupItem] = []
    @State private var followupCounts: [String: Int] = [:]
    @State private var followupScope: String = "active"
    @State private var followupLoading = false
    @State private var followupError: String?
    @State private var isLoading = true
    @State private var isPolling = false
    @State private var selectMode = false
    @State private var checkedIds: Set<Int> = []
    @State private var classifyingMessageIds: Set<Int> = []
    @State private var selectedMessage: InboxMessageItem?
    @State private var toast: String?
    @State private var floatTray = false

    private let inboxSyncTimer = Timer.publish(every: 20, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Header
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Inbox")
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text(
                                selectMode
                                    ? "\(checkedIds.count) mail(s) checked"
                                    : "\(messages.count) client conversation(s)"
                            )
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(selectMode ? ProspectraPalette.emerald : ProspectraPalette.textSecondary)
                            .contentTransition(.numericText())
                            .animation(.spring(response: 0.35, dampingFraction: 0.8), value: messages.count)
                            .animation(.spring(response: 0.35, dampingFraction: 0.8), value: checkedIds.count)
                        }
                        Spacer()

                        if !messages.isEmpty {
                            Button {
                                Haptics.tap()
                                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                                    if !selectMode {
                                        selectMode = true
                                    } else if checkedIds.count < messages.count {
                                        checkedIds = Set(messages.map(\.id))
                                    } else {
                                        checkedIds.removeAll()
                                        selectMode = false
                                    }
                                }
                            } label: {
                                Text(!selectMode ? "Select" : (checkedIds.count < messages.count ? "All" : "Done"))
                                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                                    .foregroundStyle(selectMode ? Color.black : .white)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .background(Capsule().fill(selectMode ? ProspectraPalette.emerald : ProspectraPalette.surfaceHigh))
                            }
                            .buttonStyle(TactileButtonStyle())
                        }

                        Button {
                            pollNow()
                        } label: {
                            HStack(spacing: 6) {
                                Image(systemName: "arrow.triangle.2.circlepath")
                                    .font(.system(size: 12, weight: .bold))
                                    .rotationEffect(.degrees(isPolling ? 360 : 0))
                                    .animation(
                                        isPolling ? .linear(duration: 0.9).repeatForever(autoreverses: false) : .default,
                                        value: isPolling
                                    )
                                Text(isPolling ? "Syncing" : "Sync")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 8)
                            .background(Capsule().fill(Color.white))
                            .metallicShimmer()
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isPolling)
                    }
                    .padding(.horizontal, 18)

                    // Minimal Replies | Follow-Ups workspace toggle (preserves exact 5-tab dock)
                    HStack(spacing: 6) {
                        Button {
                            Haptics.tap()
                            withAnimation(.spring(response: 0.28, dampingFraction: 0.8)) {
                                activeTab = "replies"
                            }
                        } label: {
                            Text("Replies")
                                .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                .foregroundStyle(activeTab == "replies" ? Color.black : ProspectraPalette.textSecondary)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 7)
                                .background(Capsule().fill(activeTab == "replies" ? Color.white : .clear))
                        }
                        .buttonStyle(.plain)

                        Button {
                            Haptics.tap()
                            withAnimation(.spring(response: 0.28, dampingFraction: 0.8)) {
                                activeTab = "followups"
                            }
                            Task { await loadFollowups() }
                        } label: {
                            HStack(spacing: 5) {
                                Text("Follow-Ups")
                                let overdue = followupCounts["overdue"] ?? 0
                                let activeCnt = followupCounts["active"] ?? 0
                                if overdue > 0 {
                                    Text("\(overdue)")
                                        .font(.system(size: 10, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 1)
                                        .background(Capsule().fill(ProspectraPalette.coral))
                                } else if activeCnt > 0 {
                                    Text("\(activeCnt)")
                                        .font(.system(size: 10, weight: .bold, design: .rounded))
                                        .foregroundStyle(activeTab == "followups" ? Color.black.opacity(0.65) : ProspectraPalette.textMuted)
                                }
                            }
                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(activeTab == "followups" ? Color.black : ProspectraPalette.textSecondary)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 7)
                            .background(Capsule().fill(activeTab == "followups" ? Color.white : .clear))
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(3)
                    .background(Capsule().fill(ProspectraPalette.surface))
                    .padding(.horizontal, 18)

                    if activeTab == "followups" {
                        followupsWorkspace
                    } else if isLoading && messages.isEmpty {
                        LuxuryPreloaderView()
                        Spacer()
                    } else if messages.isEmpty {
                        VStack(spacing: 14) {
                            ZStack {
                                Circle()
                                    .fill(Color.white.opacity(0.08))
                                    .frame(width: 68, height: 68)
                                Image(systemName: "tray.fill")
                                    .font(.system(size: 26))
                                    .foregroundStyle(.white)
                                    .offset(y: floatTray ? -3.5 : 2.5)
                            }
                            .onAppear {
                                withAnimation(.easeInOut(duration: 2.0).repeatForever(autoreverses: true)) {
                                    floatTray = true
                                }
                            }
                            Text("No Replies Yet")
                                .font(.system(size: 18, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text("When a business owner replies to your outreach, it lands here immediately with 1-tap Reply, Suppress, or Delete.")
                                .font(.system(size: 13.5))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .multilineTextAlignment(.center)
                        }
                        .frame(maxWidth: .infinity)
                        .designerCard(radius: 26, padding: 28)
                        .padding(.horizontal, 18)
                        Spacer()
                    } else {
                        ScrollView(showsIndicators: false) {
                            LazyVStack(spacing: 10) {
                                ForEach(Array(messages.enumerated()), id: \.element.id) { idx, msg in
                                    SwipeActionsRow(
                                        onDelete: { deleteSingle(msg) },
                                        onSuppress: { suppressSingle(msg) }
                                    ) {
                                        inboxRow(msg)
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
                            await loadInbox()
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
            .sheet(item: $selectedMessage) { msg in
                ReplyComposerSheet(
                    message: msg,
                    onSent: { Task { await loadInbox() } },
                    onSuppress: { suppressSingle(msg) },
                    onDelete: { deleteSingle(msg) }
                )
            }
        }
        .task {
            await loadInbox()
            await loadFollowups()
        }
        .onReceive(inboxSyncTimer) { _ in
            guard !selectMode else { return }
            Task {
                await loadInbox()
                if activeTab == "followups" { await loadFollowups() }
            }
        }
    }

    private var followupsWorkspace: some View {
        VStack(spacing: 12) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 7) {
                    ForEach([("active", "Active"), ("overdue", "Overdue"), ("due_today", "Due Today"), ("upcoming", "Upcoming"), ("completed", "Done")], id: \.0) { key, label in
                        let selected = followupScope == key
                        let cnt = followupCounts[key]
                        Button {
                            Haptics.tap()
                            followupScope = key
                            Task { await loadFollowups() }
                        } label: {
                            HStack(spacing: 4) {
                                Text(label)
                                if let cnt, cnt > 0 {
                                    Text("\(cnt)")
                                        .font(.system(size: 10, weight: .bold))
                                        .foregroundStyle(selected ? Color.black.opacity(0.65) : (key == "overdue" ? ProspectraPalette.coral : ProspectraPalette.textMuted))
                                }
                            }
                            .font(.system(size: 12, weight: .semibold, design: .rounded))
                            .foregroundStyle(selected ? Color.black : ProspectraPalette.textSecondary)
                            .padding(.horizontal, 13)
                            .padding(.vertical, 6.5)
                            .background(Capsule().fill(selected ? Color.white : ProspectraPalette.surface))
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 18)
            }

            if followupLoading && followups.isEmpty {
                LuxuryPreloaderView()
                Spacer()
            } else if let err = followupError, followups.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 26))
                        .foregroundStyle(ProspectraPalette.amber)
                    Text(err)
                        .font(.system(size: 12.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .multilineTextAlignment(.center)
                    Button("Retry") { Task { await loadFollowups() } }
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(Color.black)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 8)
                        .background(Capsule().fill(Color.white))
                }
                .frame(maxWidth: .infinity)
                .designerCard(radius: 24, padding: 24)
                .padding(.horizontal, 18)
                Spacer()
            } else if followups.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "calendar.badge.checkmark")
                        .font(.system(size: 28))
                        .foregroundStyle(ProspectraPalette.emerald)
                    Text("No follow-ups here")
                        .font(.system(size: 16, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                    Text("Confirm a WhatsApp/DM send or schedule a follow-up from any Lead Profile.")
                        .font(.system(size: 12.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .designerCard(radius: 24, padding: 26)
                .padding(.horizontal, 18)
                Spacer()
            } else {
                ScrollView(showsIndicators: false) {
                    LazyVStack(spacing: 10) {
                        ForEach(followups) { fu in
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(spacing: 8) {
                                    Text(fu.channel.uppercased())
                                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 7)
                                        .padding(.vertical, 3)
                                        .background(Capsule().fill(Color.white.opacity(0.12)))
                                    Text(fu.businessName)
                                        .font(.system(size: 14.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .lineLimit(1)
                                    Spacer()
                                    if fu.isOverdue {
                                        PillTag(text: "OVERDUE", color: ProspectraPalette.coral)
                                    } else if fu.isDueToday {
                                        PillTag(text: "TODAY", color: ProspectraPalette.amber)
                                    }
                                }
                                Text("\(fu.city), \(fu.countryCode)  ·  \(fu.dueLocalLabel)")
                                    .font(.system(size: 11.5, weight: .medium))
                                    .foregroundStyle(fu.isOverdue ? ProspectraPalette.coral : ProspectraPalette.textSecondary)
                                Text(fu.note)
                                    .font(.system(size: 12.5))
                                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.9))
                                    .lineLimit(2)

                                if fu.status == "scheduled" {
                                    HStack(spacing: 8) {
                                        Button {
                                            actOnFollowupItem(fu, action: "complete")
                                        } label: {
                                            Label("Done", systemImage: "checkmark")
                                                .font(.system(size: 12, weight: .bold, design: .rounded))
                                                .foregroundStyle(Color.black)
                                                .frame(maxWidth: .infinity)
                                                .padding(.vertical, 8)
                                                .background(Capsule().fill(ProspectraPalette.emerald))
                                        }
                                        .buttonStyle(TactileButtonStyle())

                                        Button {
                                            let nextISO = ISO8601DateFormatter().string(from: Date().addingTimeInterval(2 * 86400))
                                            actOnFollowupItem(fu, action: "reschedule", dueAt: nextISO)
                                        } label: {
                                            Label("+2d", systemImage: "clock.arrow.circlepath")
                                                .font(.system(size: 12, weight: .semibold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .padding(.horizontal, 16)
                                                .padding(.vertical, 8)
                                                .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                                        }
                                        .buttonStyle(TactileButtonStyle())

                                        Button {
                                            actOnFollowupItem(fu, action: "cancel")
                                        } label: {
                                            Image(systemName: "xmark")
                                                .font(.system(size: 11.5, weight: .bold))
                                                .foregroundStyle(ProspectraPalette.textSecondary)
                                                .frame(width: 34, height: 32)
                                                .background(Circle().fill(Color.white.opacity(0.08)))
                                        }
                                        .buttonStyle(TactileButtonStyle())
                                    }
                                }
                            }
                            .designerCard(radius: 20, padding: 14)
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.bottom, 104)
                }
                .refreshable {
                    await loadFollowups()
                }
            }
        }
    }

    private func loadFollowups() async {
        followupLoading = followups.isEmpty
        followupError = nil
        do {
            let res = try await api.fetchFollowups(scope: followupScope, limit: 50, offset: 0)
            withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                self.followups = res.items
                self.followupCounts = res.counts
            }
        } catch {
            self.followupError = error.localizedDescription
        }
        followupLoading = false
    }

    private func actOnFollowupItem(_ fu: FollowupItem, action: String, dueAt: String? = nil) {
        Haptics.tap()
        Task {
            do {
                _ = try await api.updateFollowup(leadId: fu.leadId, followupId: fu.id, action: action, dueAt: dueAt)
                Haptics.success()
                await loadFollowups()
            } catch {
                Haptics.error()
                toast = error.localizedDescription
            }
        }
    }

    private func inboxRow(_ msg: InboxMessageItem) -> some View {
        let isChecked = checkedIds.contains(msg.id)
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                if selectMode {
                    Button {
                        toggleCheck(msg.id)
                    } label: {
                        AnimatedCheckCircle(checked: isChecked)
                            .padding(.top, 6)
                    }
                    .buttonStyle(.plain)
                }

                BrandAvatarView(name: msg.businessName ?? msg.fromEmail ?? "CL", size: 42)
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(msg.businessName ?? msg.fromEmail ?? "Prospect")
                            .font(.system(size: 15, weight: .bold, design: .rounded))
                            .foregroundStyle(ProspectraPalette.textPrimary)
                            .lineLimit(1)
                        Spacer()
                        let inboxLabel = msg.sentiment ?? (msg.status == "bounced" ? "bounced" : nil)
                        if let s = inboxLabel {
                            PillTag(
                                text: s.uppercased(),
                                color: s.lowercased() == "bounced"
                                    ? ProspectraPalette.coral
                                    : (s.lowercased().contains("pos") ? ProspectraPalette.emerald : ProspectraPalette.amber)
                            )
                        }
                    }
                    Text(msg.subject)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.9))
                        .lineLimit(1)
                    Text(msg.body)
                        .font(.system(size: 12.5))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(2)

                    let hasReceived = FetchedDateFormatter.parse(msg.receivedAt) != nil
                    let hasSent = FetchedDateFormatter.parse(msg.sentAt) != nil
                    if hasReceived || hasSent {
                        HStack(spacing: 10) {
                            if hasSent {
                                HStack(spacing: 3.5) {
                                    Image(systemName: "paperplane")
                                        .font(.system(size: 9.5, weight: .semibold))
                                    Text("Sent \(FetchedDateFormatter.label(for: msg.sentAt))")
                                        .font(.system(size: 10.5, weight: .medium, design: .rounded))
                                }
                                .foregroundStyle(ProspectraPalette.textMuted)
                                .lineLimit(1)
                            }
                            if hasReceived {
                                HStack(spacing: 3.5) {
                                    Image(systemName: "arrow.down.left")
                                        .font(.system(size: 9.5, weight: .semibold))
                                    Text("Reply \(FetchedDateFormatter.label(for: msg.receivedAt))")
                                        .font(.system(size: 10.5, weight: .medium, design: .rounded))
                                }
                                .foregroundStyle(ProspectraPalette.textSecondary)
                                .lineLimit(1)
                            }
                        }
                        .padding(.top, 2)
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                if selectMode {
                    toggleCheck(msg.id)
                } else if msg.status == "received" {
                    Haptics.tap()
                    selectedMessage = msg
                }
            }

            if !selectMode {
                HStack(spacing: 8) {
                    if msg.status == "received" {
                        Button {
                            Haptics.tap()
                            selectedMessage = msg
                        } label: {
                            Label("Reply", systemImage: "arrowshape.turn.up.left.fill")
                                .font(.system(size: 12, weight: .bold, design: .rounded))
                                .foregroundStyle(Color.black)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 8)
                                .background(Capsule().fill(Color.white))
                        }
                        .buttonStyle(TactileButtonStyle())
                    }

                    Button {
                        suppressSingle(msg)
                    } label: {
                        Label("Suppress", systemImage: "hand.raised.slash.fill")
                            .font(.system(size: 12, weight: .semibold, design: .rounded))
                            .foregroundStyle(ProspectraPalette.amber)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(Capsule().fill(ProspectraPalette.amber.opacity(0.14)))
                    }
                    .buttonStyle(TactileButtonStyle())

                    Button {
                        deleteSingle(msg)
                    } label: {
                        Image(systemName: "trash.fill")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.coral)
                            .padding(8.5)
                            .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                    }
                    .buttonStyle(TactileButtonStyle())
                }
            }

            if !selectMode && msg.status == "received" && (msg.sentiment ?? "unknown").lowercased() == "unknown" {
                Button {
                    recheckReplyType(msg)
                } label: {
                    Label(
                        classifyingMessageIds.contains(msg.id) ? "Checking Reply…" : "Review Reply Type",
                        systemImage: classifyingMessageIds.contains(msg.id) ? "hourglass" : "sparkles.magnifyingglass"
                    )
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background(Capsule().fill(Color.white.opacity(0.08)))
                }
                .buttonStyle(TactileButtonStyle())
                .disabled(classifyingMessageIds.contains(msg.id))
                Text("No reply is sent. A detected opt-out is suppressed automatically.")
                    .font(.system(size: 10.5))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }
        }
        .designerCard(radius: 20, padding: 15)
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

    private func deleteSingle(_ msg: InboxMessageItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            messages.removeAll { $0.id == msg.id }
            checkedIds.remove(msg.id)
        }
        Task {
            do {
                try await api.deleteInboxMessage(id: msg.id)
                showToast("Deleted mail")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast("Delete failed: \(error.localizedDescription)")
                await loadInbox()
            }
        }
    }

    private func recheckReplyType(_ msg: InboxMessageItem) {
        guard !classifyingMessageIds.contains(msg.id) else { return }
        classifyingMessageIds.insert(msg.id)
        Task {
            defer { classifyingMessageIds.remove(msg.id) }
            do {
                let result = try await api.classifyInboxReply(messageId: msg.id)
                await loadInbox()
                if result.changed {
                    Haptics.success()
                    showToast("Reply classified: \(result.sentiment.replacingOccurrences(of: "_", with: " "))")
                } else {
                    showToast("No clear type found; left for manual review.")
                }
            } catch {
                Haptics.error()
                showToast("Classification failed: \(error.localizedDescription)")
            }
        }
    }

    private func suppressSingle(_ msg: InboxMessageItem) {
        Haptics.warning()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            messages.removeAll { $0.id == msg.id }
            checkedIds.remove(msg.id)
        }
        Task {
            do {
                if let em = msg.fromEmail, !em.isEmpty {
                    try? await api.addSuppression(value: em, type: "email")
                }
                try await api.bulkInboxAction(ids: [msg.id], action: "suppress")
                showToast("Suppressed sender")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast("Suppress failed: \(error.localizedDescription)")
                await loadInbox()
            }
        }
    }

    private func bulkDeleteChecked() {
        let ids = Array(checkedIds)
        guard !ids.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            messages.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        Task {
            do {
                try await api.bulkInboxAction(ids: ids, action: "delete")
                showToast("Deleted \(ids.count) mail(s)")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast("Bulk delete failed: \(error.localizedDescription)")
                await loadInbox()
            }
        }
    }

    private func bulkSuppressChecked() {
        let selected = messages.filter { checkedIds.contains($0.id) }
        let ids = selected.map(\.id)
        guard !ids.isEmpty else { return }
        Haptics.warning()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.8)) {
            messages.removeAll { checkedIds.contains($0.id) }
            checkedIds.removeAll()
            selectMode = false
        }
        Task {
            do {
                for m in selected {
                    if let em = m.fromEmail, !em.isEmpty {
                        try? await api.addSuppression(value: em, type: "email")
                    }
                }
                try await api.bulkInboxAction(ids: ids, action: "suppress")
                showToast("Suppressed \(ids.count) sender(s)")
                _ = try? await api.fetchOverview()
            } catch {
                Haptics.error()
                showToast("Suppress failed: \(error.localizedDescription)")
                await loadInbox()
            }
        }
    }

    private func loadInbox() async {
        isLoading = messages.isEmpty
        if let list = try? await api.fetchInbox(limit: 50) {
            withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
                self.messages = list
                self.checkedIds = self.checkedIds.intersection(Set(list.map(\.id)))
            }
        }
        isLoading = false
    }

    private func pollNow() {
        Haptics.impact()
        isPolling = true
        Task {
            try? await api.pollInboxNow()
            await loadInbox()
            Haptics.success()
            showToast("Inbox synced")
            isPolling = false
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

// MARK: - Reply Composer Sheet with Suppress & Delete

private struct ReplyComposerSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    let message: InboxMessageItem
    let onSent: () -> Void
    let onSuppress: () -> Void
    let onDelete: () -> Void

    @State private var subject: String = ""
    @State private var bodyText: String = ""
    @State private var isSending = false

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(message.businessName ?? message.fromEmail ?? "Prospect")
                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            if let em = message.fromEmail {
                                Text(em)
                                    .font(.system(size: 12))
                                    .foregroundStyle(ProspectraPalette.textMuted)
                            }
                            let hasSent = FetchedDateFormatter.parse(message.sentAt) != nil
                            let hasReceived = FetchedDateFormatter.parse(message.receivedAt) != nil
                            if hasSent || hasReceived {
                                HStack(spacing: 12) {
                                    if hasSent {
                                        Label("Sent \(FetchedDateFormatter.label(for: message.sentAt))", systemImage: "paperplane")
                                            .font(.system(size: 11, weight: .medium, design: .rounded))
                                            .foregroundStyle(ProspectraPalette.textMuted)
                                    }
                                    if hasReceived {
                                        Label("Reply \(FetchedDateFormatter.label(for: message.receivedAt))", systemImage: "arrow.down.left")
                                            .font(.system(size: 11, weight: .medium, design: .rounded))
                                            .foregroundStyle(ProspectraPalette.textSecondary)
                                    }
                                }
                            }
                            Text(message.body)
                                .font(.system(size: 13.5))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        .designerCard(radius: 20, padding: 15)

                        VStack(alignment: .leading, spacing: 6) {
                            Text("YOUR REPLY")
                                .font(.system(size: 10.5, weight: .bold, design: .rounded))
                                .tracking(1)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextEditor(text: $bodyText)
                                .font(.system(size: 14.5))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                                .scrollContentBackground(.hidden)
                                .frame(minHeight: 175)
                                .padding(12)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        Button {
                            sendReply()
                        } label: {
                            HStack {
                                if isSending { ProgressView().tint(.black) }
                                Text("Send Reply")
                                    .font(.system(size: 15, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(Capsule().fill(Color.white))
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isSending || bodyText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                        HStack(spacing: 10) {
                            Button {
                                onSuppress()
                                dismiss()
                            } label: {
                                Label("Suppress Sender", systemImage: "hand.raised.slash.fill")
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
                                Label("Delete Mail", systemImage: "trash.fill")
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
            }
            .navigationTitle("Reply")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
            }
        }
        .onAppear {
            subject = message.replySuggestion?.subject ?? "Re: \(message.subject)"
            bodyText = message.replySuggestion?.body ?? ""
        }
    }

    private func sendReply() {
        isSending = true
        Task {
            try? await api.sendInboxReply(messageId: message.id, subject: subject, body: bodyText)
            Haptics.success()
            onSent()
            dismiss()
        }
    }
}
