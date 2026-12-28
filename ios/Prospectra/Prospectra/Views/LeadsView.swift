import SwiftUI
import UIKit

struct LeadsView: View {
    @EnvironmentObject var api: APIClient
    @Binding var telemetryRoute: TelemetryRoute?

    @State private var leads: [LeadItem] = []
    @State private var searchText = ""
    @State private var activeFilter: String = "all"
    @State private var isLoading = true
    @State private var selectedLead: LeadItem?
    @Namespace private var filterNS

    private let filters: [(String, String)] = [
        ("all", "All"),
        ("hot", "Hot"),
        ("whatsapp", "WhatsApp"),
        ("no_site", "No Site"),
    ]

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                VStack(spacing: 14) {
                    // Header
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(telemetryRoute?.title ?? "Leads")
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundStyle(ProspectraPalette.textPrimary)
                            Text("\(leads.count) businesses indexed")
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        Spacer()
                        if telemetryRoute != nil {
                            Button {
                                Haptics.tap()
                                telemetryRoute = nil
                                Task { await loadLeads() }
                            } label: {
                                Label("Clear Filter", systemImage: "xmark.circle.fill")
                                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                                    .foregroundStyle(ProspectraPalette.ice)
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, 6)
                                    .background(Capsule().fill(ProspectraPalette.cobalt.opacity(0.18)))
                            }
                            .buttonStyle(.plain)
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

                    // Filter Pills
                    if telemetryRoute == nil {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(filters, id: \.0) { key, title in
                                    let active = activeFilter == key
                                    Button {
                                        Haptics.tap()
                                        withAnimation(.spring(response: 0.28, dampingFraction: 0.8)) {
                                            activeFilter = key
                                        }
                                        Task { await loadLeads() }
                                    } label: {
                                        Text(title)
                                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                            .foregroundStyle(active ? .white : ProspectraPalette.textSecondary)
                                            .padding(.horizontal, 15)
                                            .padding(.vertical, 7)
                                            .background {
                                                if active {
                                                    Capsule()
                                                        .fill(ProspectraPalette.cobalt)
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
                    }

                    // Leads List (Revolut / Mercury clean rows)
                    if isLoading && leads.isEmpty {
                        VStack(spacing: 10) {
                            ShimmerCard(height: 76)
                            ShimmerCard(height: 76)
                            ShimmerCard(height: 76)
                        }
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
                                    Button {
                                        Haptics.tap()
                                        selectedLead = lead
                                    } label: {
                                        leadRow(lead)
                                    }
                                    .buttonStyle(TactileButtonStyle(scale: 0.98))
                                    .staggerEntrance(index: min(idx, 6))
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, 104)
                        }
                        .refreshable {
                            Haptics.tap()
                            await loadLeads()
                        }
                    }
                }
                .padding(.top, 10)
            }
            .navigationBarHidden(true)
            .sheet(item: $selectedLead) { lead in
                LeadDetailSheet(lead: lead) {
                    Task { await loadLeads() }
                }
            }
        }
        .task { await loadLeads() }
        .onChange(of: telemetryRoute) { _, _ in
            Task { await loadLeads() }
        }
    }

    private func leadRow(_ lead: LeadItem) -> some View {
        HStack(spacing: 13) {
            BrandAvatarView(name: lead.businessName, size: 44)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(lead.businessName)
                        .font(.system(size: 15, weight: .semibold, design: .rounded))
                        .foregroundStyle(ProspectraPalette.textPrimary)
                        .lineLimit(1)
                    if lead.needBucket.lowercased() == "hot" {
                        Circle()
                            .fill(ProspectraPalette.coral)
                            .frame(width: 6, height: 6)
                    }
                }

                Text("\(lead.city), \(lead.countryCode)  ·  \(lead.nicheKey.replacingOccurrences(of: "_", with: " ").capitalized)")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(ProspectraPalette.textSecondary)
                    .lineLimit(1)

                HStack(spacing: 8) {
                    if let email = lead.primaryEmail, !email.isEmpty {
                        Label("Email", systemImage: "envelope.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.ice)
                    }
                    if lead.whatsappCapable == true {
                        Label("WhatsApp", systemImage: "message.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(ProspectraPalette.emerald)
                    }
                    if let ws = lead.websiteStatus, !ws.isEmpty {
                        Text(ws.replacingOccurrences(of: "_", with: " ").lowercased())
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(ProspectraPalette.textMuted)
                            .lineLimit(1)
                    }
                }
            }

            Spacer()

            VStack(alignment: .trailing, spacing: 4) {
                if let score = lead.needScore {
                    Text("\(score)")
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .foregroundStyle(score >= 70 ? ProspectraPalette.coral : ProspectraPalette.textPrimary)
                }
                Image(systemName: "chevron.right")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(ProspectraPalette.textMuted)
            }
        }
        .designerCard(radius: 20, padding: 14)
    }

    private func loadLeads() async {
        isLoading = leads.isEmpty
        do {
            let result = try await api.fetchLeads(
                query: searchText,
                needBucket: (telemetryRoute == nil && activeFilter == "hot") ? "hot" : "",
                whatsappOnly: telemetryRoute == nil && activeFilter == "whatsapp",
                telemetryFilter: telemetryRoute?.key ?? (activeFilter == "no_site" ? "sites_no_website" : ""),
                limit: 120
            )
            withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
                self.leads = result
            }
        } catch {
            // ignore transient error
        }
        isLoading = false
    }
}

// MARK: - Lead Detail Sheet

private struct LeadDetailSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) var dismiss
    @Environment(\.openURL) var openURL

    let lead: LeadItem
    let onUpdated: () -> Void

    @State private var dmScript: DMScriptResponse?
    @State private var busyAction: String?
    @State private var feedback: String?

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()
                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        // Top Business Card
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
                                    PillTag(text: lead.needBucket.uppercased(), color: lead.needBucket.lowercased() == "hot" ? ProspectraPalette.coral : ProspectraPalette.amber)
                                    if let q = lead.qualificationLabel {
                                        PillTag(text: q, color: ProspectraPalette.cobalt)
                                    }
                                }
                            }
                            Spacer()
                        }
                        .designerCard(radius: 22, padding: 16)

                        // Contact & Website Facts
                        VStack(spacing: 12) {
                            infoRow(icon: "envelope.fill", label: "Email", value: lead.primaryEmail ?? "None found")
                            Divider().background(Color.white.opacity(0.06))
                            infoRow(icon: "phone.fill", label: "Phone", value: lead.phone ?? "None")
                            Divider().background(Color.white.opacity(0.06))
                            infoRow(icon: "globe", label: "Website", value: lead.websiteUrl ?? lead.websiteStatus ?? "No website")
                            Divider().background(Color.white.opacity(0.06))
                            infoRow(icon: "message.fill", label: "WhatsApp", value: lead.whatsappStatus ?? (lead.whatsappCapable == true ? "Capable" : "Unverified"))
                        }
                        .designerCard(radius: 22, padding: 16)

                        // Quick Actions
                        HStack(spacing: 10) {
                            Button {
                                runVerifyWhatsApp()
                            } label: {
                                Label(busyAction == "wa" ? "Checking…" : "Verify WA", systemImage: "checkmark.message.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.emerald))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(busyAction != nil)

                            Button {
                                runAuditWebsite()
                            } label: {
                                Label(busyAction == "site" ? "Auditing…" : "Audit Site", systemImage: "safari.fill")
                                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(Capsule().fill(ProspectraPalette.cobalt))
                            }
                            .buttonStyle(TactileButtonStyle())
                            .disabled(busyAction != nil)
                        }

                        if let feedback {
                            Text(feedback)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(ProspectraPalette.emerald)
                                .padding(.horizontal, 4)
                        }

                        // WhatsApp / DM Script
                        if let dm = dmScript {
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
                                            .foregroundStyle(ProspectraPalette.ice)
                                    }
                                    .buttonStyle(.plain)
                                }

                                Text(dm.script)
                                    .font(.system(size: 14))
                                    .lineSpacing(4)
                                    .foregroundStyle(ProspectraPalette.textPrimary.opacity(0.9))

                                if let urlStr = dm.whatsappSendUrl, let url = URL(string: urlStr) {
                                    Button {
                                        Haptics.impact()
                                        openURL(url)
                                    } label: {
                                        Label("Open in WhatsApp", systemImage: "paperplane.fill")
                                            .font(.system(size: 14, weight: .semibold, design: .rounded))
                                            .foregroundStyle(.white)
                                            .frame(maxWidth: .infinity)
                                            .padding(.vertical, 12)
                                            .background(Capsule().fill(ProspectraPalette.emerald))
                                    }
                                    .buttonStyle(TactileButtonStyle())
                                    .padding(.top, 4)
                                }
                            }
                            .designerCard(radius: 22, padding: 16)
                        }
                    }
                    .padding(18)
                }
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
            dmScript = try? await api.fetchDMScript(leadId: lead.id)
        }
    }

    private func infoRow(icon: String, label: String, value: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(.system(size: 13.5, weight: .semibold))
                .foregroundStyle(ProspectraPalette.cobalt)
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

    private func runVerifyWhatsApp() {
        busyAction = "wa"
        Task {
            if let res = try? await api.verifyWhatsApp(leadId: lead.id) {
                Haptics.success()
                feedback = "WhatsApp: \(res.whatsappStatus)"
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
