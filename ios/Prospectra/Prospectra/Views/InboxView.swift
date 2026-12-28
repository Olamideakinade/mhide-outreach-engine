import SwiftUI

struct InboxView: View {
    @EnvironmentObject var api: APIClient
    @State private var messages: [InboxMessageItem] = []
    @State private var isLoading = true
    @State private var isPolling = false
    @State private var selectedMessage: InboxMessageItem?

    private let inboxSyncTimer = Timer.publish(every: 20, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Header
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Inbox")
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text("\(messages.count) client conversation(s)")
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        Spacer()
                        Button {
                            pollNow()
                        } label: {
                            HStack(spacing: 6) {
                                if isPolling {
                                    ProgressView().scaleEffect(0.8).tint(.white)
                                } else {
                                    Image(systemName: "arrow.triangle.2.circlepath")
                                        .font(.system(size: 12, weight: .bold))
                                }
                                Text("Sync")
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 8)
                            .background(Capsule().fill(Color.white))
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isPolling)
                    }
                    .padding(.horizontal, 18)

                    if isLoading && messages.isEmpty {
                        VStack(spacing: 10) {
                            ShimmerCard(height: 86)
                            ShimmerCard(height: 86)
                        }
                        .padding(.horizontal, 18)
                        Spacer()
                    } else if messages.isEmpty {
                        VStack(spacing: 14) {
                            ZStack {
                                Circle()
                                    .fill(ProspectraPalette.cobalt.opacity(0.14))
                                    .frame(width: 64, height: 64)
                                Image(systemName: "tray.fill")
                                    .font(.system(size: 26))
                                    .foregroundStyle(ProspectraPalette.brandGradient)
                            }
                            Text("No Replies Yet")
                                .font(.system(size: 18, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text("When a business owner replies to your outreach, it lands here immediately with a one-tap AI response.")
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
                                    Button {
                                        Haptics.tap()
                                        selectedMessage = msg
                                    } label: {
                                        inboxRow(msg)
                                    }
                                    .buttonStyle(TactileButtonStyle(scale: 0.98))
                                    .staggerEntrance(index: min(idx, 6))
                                    .creativeScrollMotion()
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, 104)
                        }
                        .refreshable {
                            Haptics.tap()
                            await loadInbox()
                        }
                    }
                }
                .padding(.top, 10)
            }
            .navigationBarHidden(true)
            .sheet(item: $selectedMessage) { msg in
                ReplyComposerSheet(message: msg) {
                    Task { await loadInbox() }
                }
            }
        }
        .task { await loadInbox() }
        .onReceive(inboxSyncTimer) { _ in
            Task { await loadInbox() }
        }
    }

    private func inboxRow(_ msg: InboxMessageItem) -> some View {
        HStack(alignment: .top, spacing: 12) {
            BrandAvatarView(name: msg.businessName ?? msg.fromEmail ?? "CL", size: 42)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(msg.businessName ?? msg.fromEmail ?? "Prospect")
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .lineLimit(1)
                    Spacer()
                    if let s = msg.sentiment {
                        PillTag(
                            text: s.uppercased(),
                            color: s.lowercased().contains("pos") ? ProspectraPalette.emerald : ProspectraPalette.amber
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
            }
        }
        .designerCard(radius: 20, padding: 15)
    }

    private func loadInbox() async {
        isLoading = messages.isEmpty
        if let list = try? await api.fetchInbox(limit: 50) {
            withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
                self.messages = list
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
            isPolling = false
        }
    }
}

// MARK: - Reply Composer Sheet

private struct ReplyComposerSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    let message: InboxMessageItem
    let onSent: () -> Void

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
                                .frame(minHeight: 190)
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
                                if isSending { ProgressView().tint(.white) }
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
