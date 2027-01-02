import SwiftUI

struct SettingsView: View {
    @EnvironmentObject var api: APIClient
    @State private var overview: OverviewResponse?
    @State private var suppressions: [SuppressionItem] = []
    @State private var newSuppressValue = ""
    @State private var sfxEnabled = SoundEngine.shared.isEnabled
    @State private var searchProvider: String = "brave"
    @State private var newSearchApiKey: String = ""
    @State private var savedBraveKey: String = ""
    @State private var savedYepKey: String = ""
    @State private var searchQuotaExhausted: Bool = false
    @State private var isTestingSearch: Bool = false
    @State private var searchTestResult: SearchProviderTestResponse? = nil
    @State private var mailboxes: [MailboxItem] = []
    @State private var showAddMailbox = false
    @State private var newMailboxEmail = ""
    @State private var newMailboxPassword = ""
    @State private var newMailboxLabel = ""
    @State private var newMailboxCap: Double = 15
    @State private var testingMailboxEmail: String? = nil
    @State private var updatingMailboxEmail: String? = nil
    @State private var isUpdating = false
    @State private var toast: String?

    private var healthyMailboxCap: Int {
        mailboxes.reduce(0) { total, mailbox in
            guard mailbox.enabled, ["active", "full"].contains(mailbox.status) else {
                return total
            }
            return total + mailbox.effectiveCap
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(spacing: 18) {
                        // Header
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Control")
                                    .font(.system(size: 24, weight: .bold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                Text("Engine safety, autopilot & workspace")
                                    .font(.system(size: 12.5, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                            }
                            Spacer()
                        }

                        if let ov = overview {
                            // Clean Monochrome Engine Status Banner
                            HStack(spacing: 14) {
                                LivePulseDot(
                                    color: ov.status.globalPause ? ProspectraPalette.amber : ProspectraPalette.emerald,
                                    size: 9
                                )
                                .padding(.leading, 4)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(ov.status.globalPause ? "ENGINE PAUSED" : "24/7 ENGINE ACTIVE")
                                        .font(.system(size: 13.5, weight: .bold, design: .rounded))
                                        .tracking(0.8)
                                        .foregroundStyle(.white)
                                    Text(ov.status.dryRun ? "Simulation Mode · Safe Testing" : "Live Cloud Dispatch · \(ov.status.senderEmail)")
                                        .font(.system(size: 12))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                        .lineLimit(1)
                                }
                                Spacer()
                            }
                            .designerCard(radius: 22, padding: 16)
                            .staggerEntrance(index: 0)

                            // Engine Switches Card
                            VStack(spacing: 0) {
                                switchRow(
                                    title: "24/7 Cloud Autopilot",
                                    subtitle: "Auto-discover, draft & send in morning windows",
                                    icon: "sparkles",
                                    color: ProspectraPalette.cobalt,
                                    isOn: ov.autopilot.enabled
                                ) { val in
                                    patchAutopilot(["enabled": val], label: val ? "Autopilot ON" : "Autopilot OFF")
                                }

                                Divider().background(Color.white.opacity(0.06))

                                switchRow(
                                    title: "Live Sending Mode",
                                    subtitle: ov.status.dryRun ? "Simulation only (no real emails)" : "Sending real emails from \(ov.status.senderEmail)",
                                    icon: "paperplane.fill",
                                    color: ProspectraPalette.emerald,
                                    isOn: !ov.status.dryRun
                                ) { val in
                                    patchRuntime(["dry_run": !val], label: val ? "LIVE Mode ON" : "Simulation Mode")
                                }

                                Divider().background(Color.white.opacity(0.06))

                                switchRow(
                                    title: "Approval Review Gate",
                                    subtitle: "Hold drafts for your swipe approval before sending",
                                    icon: "checkmark.shield.fill",
                                    color: ProspectraPalette.ice,
                                    isOn: ov.status.reviewMode
                                ) { val in
                                    patchRuntime(["review_mode": val], label: val ? "Review Gate ON" : "Auto-Send ON")
                                }

                                Divider().background(Color.white.opacity(0.06))

                                switchRow(
                                    title: "Pause Dentists",
                                    subtitle: "Reserve 100% of daily emails for high-reply owner niches",
                                    icon: "pause.circle.fill",
                                    color: ProspectraPalette.amber,
                                    isOn: ov.status.pauseDentists ?? true
                                ) { val in
                                    patchRuntime(["pause_dentists": val], label: val ? "Dentists Paused" : "Dentists Active")
                                }

                                Divider().background(Color.white.opacity(0.06))

                                switchRow(
                                    title: "Sound Effects & Chimes",
                                    subtitle: "Subtle UI clicks, send whoosh & notification bell",
                                    icon: "speaker.wave.2.fill",
                                    color: ProspectraPalette.modernGreen,
                                    isOn: sfxEnabled
                                ) { val in
                                    sfxEnabled = val
                                    SoundEngine.shared.isEnabled = val
                                    if val { SoundEngine.shared.notify() }
                                    showToast(val ? "Sound Effects ON" : "Sound Effects Muted")
                                }

                                Button {
                                    Haptics.impact()
                                    NotificationManager.shared.requestPermission()
                                    NotificationManager.shared.sendTestNotification()
                                    showToast("Test alert & chime fired!")
                                } label: {
                                    HStack(spacing: 8) {
                                        Image(systemName: "bell.badge.fill")
                                            .font(.system(size: 12.5, weight: .semibold))
                                            .foregroundStyle(ProspectraPalette.modernGreen)
                                        Text("Test Notification & Sound")
                                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                            .foregroundStyle(.white)
                                        Spacer()
                                        Image(systemName: "chevron.right")
                                            .font(.system(size: 10.5, weight: .bold))
                                            .foregroundStyle(ProspectraPalette.textMuted)
                                    }
                                    .padding(.vertical, 8)
                                }
                                .buttonStyle(TactileButtonStyle())

                                Divider().background(Color.white.opacity(0.06))

                                switchRow(
                                    title: "Emergency Global Pause",
                                    subtitle: "Immediately freeze all outbound email dispatch",
                                    icon: "pause.circle.fill",
                                    color: ProspectraPalette.coral,
                                    isOn: ov.status.globalPause
                                ) { val in
                                    patchRuntime(["global_pause": val], label: val ? "Engine Paused" : "Engine Resumed")
                                }
                            }
                            .designerCard(radius: 22, padding: 16)
                            .staggerEntrance(index: 1)
                            .creativeScrollMotion()
                        } else {
                            ShimmerCard(height: 220)
                        }

                        // Multi-Mailbox Auto-Failover Card
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Mailboxes & Auto-Failover")
                                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                        .foregroundStyle(ProspectraPalette.textPrimary)
                                    Text("Routes through enabled, healthy mailboxes. Warm-up and bounce safety caps still apply.")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                }
                                Spacer()
                                if healthyMailboxCap > 0 {
                                    PillTag(text: "\(healthyMailboxCap)/DAY CAP", color: ProspectraPalette.emerald)
                                }
                            }

                            ForEach(mailboxes) { mb in
                                HStack(spacing: 10) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        HStack(spacing: 6) {
                                            Text(mb.label)
                                                .font(.system(size: 13, weight: .bold, design: .rounded))
                                                .foregroundStyle(.white)
                                            if mb.warmingUp {
                                                PillTag(text: "WARM-UP", color: ProspectraPalette.amber)
                                            }
                                            PillTag(
                                                text: mb.status.uppercased(),
                                                color: mb.status == "active" ? ProspectraPalette.emerald : (mb.status == "full" ? ProspectraPalette.ice : ProspectraPalette.amber)
                                            )
                                        }
                                        Text(mb.email)
                                            .font(.system(size: 11.5, design: .monospaced))
                                            .foregroundStyle(ProspectraPalette.textSecondary)
                                            .lineLimit(1)
                                        Text("Today: \(mb.sentToday)/\(mb.effectiveCap) · 7d bounce: \(Int((mb.bounceRate7d * 100).rounded()))%\(mb.statusNote.map { " · \($0)" } ?? "")")
                                            .font(.system(size: 11))
                                            .foregroundStyle(ProspectraPalette.textMuted)
                                            .lineLimit(2)
                                    }
                                    Spacer()
                                    HStack(spacing: 6) {
                                        Button {
                                            testMailboxNow(mb.email)
                                        } label: {
                                            if testingMailboxEmail == mb.email {
                                                ProgressView().scaleEffect(0.75).tint(.white)
                                            } else {
                                                Image(systemName: "bolt.shield.fill")
                                                    .font(.system(size: 12.5))
                                                    .foregroundStyle(ProspectraPalette.ice)
                                            }
                                        }
                                        .frame(width: 30, height: 30)
                                        .background(Circle().fill(Color.white.opacity(0.08)))
                                        .buttonStyle(.plain)

                                        if !mb.isPrimary {
                                            Button {
                                                toggleMailbox(mb)
                                            } label: {
                                                if updatingMailboxEmail == mb.email {
                                                    ProgressView().scaleEffect(0.75).tint(.white)
                                                } else {
                                                    Image(systemName: mb.enabled ? "pause.fill" : "play.fill")
                                                        .font(.system(size: 12))
                                                        .foregroundStyle(mb.enabled ? ProspectraPalette.amber : ProspectraPalette.emerald)
                                                }
                                            }
                                            .frame(width: 30, height: 30)
                                            .background(Circle().fill(Color.white.opacity(0.08)))
                                            .buttonStyle(.plain)
                                            .disabled(updatingMailboxEmail == mb.email)
                                            .accessibilityLabel(mb.enabled ? "Pause \(mb.label) mailbox" : "Enable \(mb.label) mailbox")

                                            Button {
                                                removeMailboxNow(mb.email)
                                            } label: {
                                                Image(systemName: "trash.fill")
                                                    .font(.system(size: 12))
                                                    .foregroundStyle(ProspectraPalette.coral)
                                            }
                                            .frame(width: 30, height: 30)
                                            .background(Circle().fill(ProspectraPalette.coral.opacity(0.14)))
                                            .buttonStyle(.plain)
                                        }
                                    }
                                }
                                .padding(11)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh.opacity(0.75))
                                )
                            }

                            if showAddMailbox {
                                VStack(spacing: 9) {
                                    TextField("Backup Gmail (e.g. name@gmail.com)", text: $newMailboxEmail)
                                        .textInputAutocapitalization(.never)
                                        .keyboardType(.emailAddress)
                                        .autocorrectionDisabled()
                                        .font(.system(size: 13))
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 10)
                                        .background(RoundedRectangle(cornerRadius: 12).fill(ProspectraPalette.surfaceHigh))

                                    SecureField("16-char Google App Password", text: $newMailboxPassword)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .font(.system(size: 13, design: .monospaced))
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 10)
                                        .background(RoundedRectangle(cornerRadius: 12).fill(ProspectraPalette.surfaceHigh))

                                    HStack(spacing: 8) {
                                        TextField("Label (e.g. Backup)", text: $newMailboxLabel)
                                            .font(.system(size: 13))
                                            .foregroundStyle(.white)
                                            .padding(.horizontal, 12)
                                            .padding(.vertical, 9)
                                            .background(RoundedRectangle(cornerRadius: 12).fill(ProspectraPalette.surfaceHigh))
                                        Text("Cap: \(Int(newMailboxCap))")
                                            .font(.system(size: 12, weight: .semibold, design: .rounded))
                                            .foregroundStyle(ProspectraPalette.emerald)
                                        Stepper("", value: $newMailboxCap, in: 5...30, step: 5)
                                            .labelsHidden()
                                    }

                                    HStack(spacing: 8) {
                                        Button {
                                            withAnimation { showAddMailbox = false }
                                        } label: {
                                            Text("Cancel")
                                                .font(.system(size: 13, weight: .semibold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .frame(maxWidth: .infinity)
                                                .padding(.vertical, 10)
                                                .background(Capsule().fill(Color.white.opacity(0.10)))
                                        }
                                        .buttonStyle(TactileButtonStyle())

                                        Button {
                                            addBackupMailbox()
                                        } label: {
                                            Text(isUpdating ? "Verifying…" : "Verify & Add")
                                                .font(.system(size: 13, weight: .bold, design: .rounded))
                                                .foregroundStyle(Color.black)
                                                .frame(maxWidth: .infinity)
                                                .padding(.vertical, 10)
                                                .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                                        }
                                        .buttonStyle(TactileButtonStyle())
                                        .disabled(isUpdating || newMailboxEmail.trimmingCharacters(in: .whitespaces).isEmpty || newMailboxPassword.count < 8)
                                    }
                                    Text("New Gmail accounts automatically warm up at 5/day (+2/day) so they stay out of spam.")
                                        .font(.system(size: 11))
                                        .foregroundStyle(ProspectraPalette.textMuted)
                                }
                            } else {
                                Button {
                                    Haptics.tap()
                                    withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                                        showAddMailbox = true
                                    }
                                } label: {
                                    Label("Add Backup Gmail", systemImage: "plus.circle.fill")
                                        .font(.system(size: 13, weight: .bold, design: .rounded))
                                        .foregroundStyle(Color.black)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 10.5)
                                        .background(Capsule().fill(Color.white))
                                        .metallicShimmer()
                                }
                                .buttonStyle(TactileButtonStyle())
                            }
                        }
                        .designerCard(radius: 22, padding: 16)
                        .staggerEntrance(index: 2)
                        .creativeScrollMotion()

                        // Search Engine Switcher & Live API Key Manager
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                Text("Search Engine")
                                    .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                Spacer()
                                if searchQuotaExhausted {
                                    PillTag(text: "QUOTA LOW", color: ProspectraPalette.coral)
                                } else {
                                    PillTag(text: searchProvider.uppercased(), color: ProspectraPalette.modernGreen)
                                }
                            }

                            HStack(spacing: 6) {
                                ForEach(["brave", "yep", "ddgs"], id: \.self) { prov in
                                    let active = searchProvider == prov
                                    Button {
                                        Haptics.tick()
                                        withAnimation(.spring(response: 0.3, dampingFraction: 0.78)) {
                                            searchProvider = prov
                                            if prov == "brave" {
                                                newSearchApiKey = savedBraveKey
                                            } else if prov == "yep" {
                                                newSearchApiKey = savedYepKey
                                            }
                                        }
                                    } label: {
                                        Text(prov == "ddgs" ? "DDGS (Free)" : prov.capitalized)
                                            .font(.system(size: 12, weight: .semibold, design: .rounded))
                                            .foregroundStyle(active ? Color.black : ProspectraPalette.textSecondary)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 8.5)
                                            .background(Capsule().fill(active ? Color.white : ProspectraPalette.surfaceHigh))
                                    }
                                    .buttonStyle(.plain)
                                }
                            }

                            if searchProvider != "ddgs" {
                                HStack(spacing: 8) {
                                    TextField("Paste \(searchProvider.capitalized) API key…", text: $newSearchApiKey)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .font(.system(size: 13, weight: .medium, design: .monospaced))
                                        .foregroundStyle(ProspectraPalette.textPrimary)
                                    if !newSearchApiKey.isEmpty {
                                        Button {
                                            Haptics.tap()
                                            newSearchApiKey = ""
                                        } label: {
                                            Image(systemName: "xmark.circle.fill")
                                                .foregroundStyle(ProspectraPalette.textMuted)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(
                                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                            }

                            Button {
                                saveSearchProvider()
                            } label: {
                                Text("Save Search Engine")
                                    .font(.system(size: 13, weight: .bold, design: .rounded))
                                    .foregroundStyle(Color.black)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 10.5)
                                    .background(Capsule().fill(Color.white))
                                    .metallicShimmer()
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(isUpdating)
                        }
                        .designerCard(radius: 22, padding: 16)
                        .staggerEntrance(index: 2)
                        .creativeScrollMotion()

                        // Suppression / Do-Not-Contact
                        VStack(alignment: .leading, spacing: 12) {
                            Text("Suppression List")
                                .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)

                            HStack(spacing: 8) {
                                TextField("Block email or domain…", text: $newSuppressValue)
                                    .textInputAutocapitalization(.never)
                                    .autocorrectionDisabled()
                                    .font(.system(size: 13.5, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 10)
                                    .background(
                                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                                            .fill(ProspectraPalette.surfaceHigh)
                                    )

                                Button {
                                    addSuppression()
                                } label: {
                                    Text("Block")
                                        .font(.system(size: 13, weight: .semibold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 16)
                                        .padding(.vertical, 10)
                                        .background(Capsule().fill(ProspectraPalette.coral))
                                }
                                .buttonStyle(TactileButtonStyle())
                                .disabled(newSuppressValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                            }

                            if !suppressions.isEmpty {
                                ForEach(suppressions.prefix(12)) { item in
                                    HStack(spacing: 10) {
                                        Text(item.value)
                                            .font(.system(size: 13, weight: .medium))
                                            .foregroundStyle(ProspectraPalette.textPrimary)
                                            .lineLimit(1)
                                        Spacer()
                                        PillTag(text: item.entryType.uppercased(), color: ProspectraPalette.textSecondary)
                                        Button {
                                            removeSuppression(item)
                                        } label: {
                                            Image(systemName: "xmark.circle.fill")
                                                .font(.system(size: 16))
                                                .foregroundStyle(ProspectraPalette.coral.opacity(0.85))
                                        }
                                        .buttonStyle(TactileButtonStyle())
                                    }
                                    .padding(.vertical, 4)
                                }
                            }
                        }
                        .designerCard(radius: 22, padding: 16)
                        .staggerEntrance(index: 2)
                        .creativeScrollMotion()

                        // Workspace & Sign Out
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Connected Endpoint")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(ProspectraPalette.textSecondary)
                                    Text(api.baseURL)
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(ProspectraPalette.textPrimary)
                                        .lineLimit(1)
                                }
                                Spacer()
                            }

                            Button {
                                Haptics.warning()
                                api.signOut()
                            } label: {
                                Text("Sign Out of Workspace")
                                    .font(.system(size: 14, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.coral)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(
                                        Capsule()
                                            .fill(ProspectraPalette.coral.opacity(0.12))
                                            .overlay(Capsule().strokeBorder(ProspectraPalette.coral.opacity(0.3), lineWidth: 1))
                                    )
                            }
                            .buttonStyle(TactileButtonStyle())
                        }
                        .designerCard(radius: 22, padding: 16)
                        .staggerEntrance(index: 3)
                        .creativeScrollMotion()
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 10)
                    .padding(.bottom, 104)
                }
            }
            .navigationBarHidden(true)
            .overlay(alignment: .top) {
                if let toast {
                    Text(toast)
                        .font(.system(size: 13, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 9)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))
                        .padding(.top, 8)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
        }
        .task { await loadAll() }
    }

    private func switchRow(
        title: String,
        subtitle: String,
        icon: String,
        color: Color,
        isOn: Bool,
        onChange: @escaping (Bool) -> Void
    ) -> some View {
        HStack(spacing: 12) {
            ZStack {
                Circle()
                    .fill(color.opacity(0.15))
                    .frame(width: 34, height: 34)
                Image(systemName: icon)
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(color)
                    .symbolEffect(.bounce, value: isOn)
            }

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 14.5, weight: .semibold))
                    .foregroundStyle(ProspectraPalette.textPrimary)
                Text(subtitle)
                    .font(.system(size: 11.5))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .lineLimit(2)
            }

            Spacer()

            Toggle("", isOn: Binding(get: { isOn }, set: { onChange($0) }))
                .labelsHidden()
                .tint(color)
                .disabled(isUpdating)
        }
        .padding(.vertical, 10)
    }

    private func loadAll() async {
        overview = try? await api.fetchOverview()
        suppressions = (try? await api.fetchSuppression()) ?? []
        if let mb = try? await api.fetchMailboxes() {
            mailboxes = mb.mailboxes
        }
        if let sp = try? await api.fetchSearchProvider() {
            searchProvider = sp.provider
            savedBraveKey = sp.braveApiKey ?? ""
            savedYepKey = sp.yepApiKey ?? ""
            newSearchApiKey = sp.provider == "yep" ? savedYepKey : savedBraveKey
            searchQuotaExhausted = sp.quotaExhausted
        }
    }

    private func addBackupMailbox() {
        Haptics.impact()
        isUpdating = true
        Task {
            do {
                let res = try await api.saveExtraMailbox(
                    email: newMailboxEmail,
                    appPassword: newMailboxPassword,
                    label: newMailboxLabel.isEmpty ? "Backup" : newMailboxLabel,
                    dailyCap: Int(newMailboxCap),
                    testConnection: true
                )
                mailboxes = res.mailboxes
                newMailboxEmail = ""
                newMailboxPassword = ""
                newMailboxLabel = ""
                withAnimation { showAddMailbox = false }
                if res.connection?.ok == true {
                    Haptics.success()
                    showToast("Backup Gmail connected & verified!")
                } else {
                    Haptics.warning()
                    showToast("Saved (check App Password: \(res.connection?.error ?? "test failed"))")
                }
            } catch {
                Haptics.error()
                showToast("Failed: \(error.localizedDescription)")
            }
            isUpdating = false
        }
    }

    private func testMailboxNow(_ email: String) {
        Haptics.tap()
        testingMailboxEmail = email
        Task {
            do {
                let res = try await api.testMailbox(email: email)
                if res.ok == true {
                    Haptics.success()
                    showToast("\(email) SMTP/IMAP OK")
                } else {
                    Haptics.warning()
                    showToast(res.error ?? "Login failed")
                }
            } catch {
                Haptics.error()
                showToast("Test failed: \(error.localizedDescription)")
            }
            testingMailboxEmail = nil
        }
    }

    private func toggleMailbox(_ mailbox: MailboxItem) {
        guard !mailbox.isPrimary else { return }
        let enabled = !mailbox.enabled
        Haptics.tap()
        updatingMailboxEmail = mailbox.email
        Task {
            do {
                let response = try await api.toggleExtraMailbox(email: mailbox.email, enabled: enabled)
                guard response.ok else {
                    throw APIError.serverError(500, "The mailbox setting was not saved.")
                }
                mailboxes = response.mailboxes
                Haptics.success()
                showToast(enabled ? "Backup mailbox enabled" : "Backup mailbox paused")
            } catch {
                Haptics.error()
                showToast("Mailbox update failed: \(error.localizedDescription)")
            }
            updatingMailboxEmail = nil
        }
    }

    private func removeMailboxNow(_ email: String) {
        Haptics.tap()
        Task {
            do {
                try await api.deleteExtraMailbox(email: email)
                await loadAll()
                showToast("Removed \(email)")
            } catch {
                Haptics.error()
                showToast("Remove failed: \(error.localizedDescription)")
            }
        }
    }

    private func saveSearchProvider() {
        Haptics.impact()
        isUpdating = true
        Task {
            do {
                try await api.updateSearchProvider(provider: searchProvider, apiKey: newSearchApiKey)
                if searchProvider == "brave", !newSearchApiKey.isEmpty {
                    savedBraveKey = newSearchApiKey
                } else if searchProvider == "yep", !newSearchApiKey.isEmpty {
                    savedYepKey = newSearchApiKey
                }
                searchQuotaExhausted = false
                Haptics.success()
                showToast("Switched to \(searchProvider.uppercased())")
            } catch {
                Haptics.error()
                showToast("Failed: \(error.localizedDescription)")
            }
            isUpdating = false
        }
    }

    private func testSearchEnginesLive() {
        Haptics.impact()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            isTestingSearch = true
        }
        Task {
            do {
                let res = try await api.testSearchProviders()
                withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                    searchTestResult = res
                    if res.ok { searchQuotaExhausted = false }
                }
                if res.ok {
                    Haptics.success()
                    showToast("Live search verified!")
                } else {
                    Haptics.warning()
                    showToast("Check engine badges below")
                }
            } catch {
                Haptics.error()
                showToast("Test error: \(error.localizedDescription)")
            }
            withAnimation { isTestingSearch = false }
        }
    }

    private func patchRuntime(_ patch: [String: Any], label: String) {
        Haptics.tap()
        isUpdating = true
        Task {
            do {
                try await api.updateRuntime(patch)
                await loadAll()
                Haptics.success()
                showToast(label)
            } catch {
                Haptics.error()
                showToast("Failed: \(error.localizedDescription)")
            }
            isUpdating = false
        }
    }

    private func patchAutopilot(_ patch: [String: Any], label: String) {
        Haptics.tap()
        isUpdating = true
        Task {
            do {
                try await api.updateAutopilot(patch)
                await loadAll()
                Haptics.success()
                showToast(label)
            } catch {
                Haptics.error()
                showToast("Failed: \(error.localizedDescription)")
            }
            isUpdating = false
        }
    }

    private func addSuppression() {
        let val = newSuppressValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !val.isEmpty else { return }
        let kind = val.contains("@") ? "email" : "domain"
        Task {
            try? await api.addSuppression(value: val, type: kind)
            newSuppressValue = ""
            await loadAll()
            Haptics.success()
            showToast("Blocked \(val)")
        }
    }

    private func removeSuppression(_ item: SuppressionItem) {
        Haptics.tap()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
            suppressions.removeAll { $0.id == item.id }
        }
        Task {
            try? await api.deleteSuppression(id: item.id)
            await loadAll()
            showToast("Unblocked \(item.value)")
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
