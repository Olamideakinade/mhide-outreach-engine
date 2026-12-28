import SwiftUI

struct LoginView: View {
    @EnvironmentObject var api: APIClient
    @State private var serverURL: String = APIClient.defaultBaseURL
    @State private var passcode: String = ""
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var appeared = false
    @Namespace private var modeNS

    private var isLocalSelected: Bool {
        serverURL.contains("127.0.0.1") || serverURL.contains("localhost")
    }

    var body: some View {
        ZStack {
            ProspectraBackdrop()

            // Subtle luxury HeroAurora silk top bleed
            Image("HeroAurora")
                .resizable()
                .scaledToFill()
                .frame(height: 300)
                .clipped()
                .opacity(0.35)
                .mask(
                    LinearGradient(
                        colors: [.white, .clear],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
                .frame(maxHeight: .infinity, alignment: .top)
                .ignoresSafeArea()
                .allowsHitTesting(false)

            ScrollView(showsIndicators: false) {
                VStack(spacing: 30) {
                    Spacer(minLength: 48)

                    // Brand Identity with floating emblem
                    VStack(spacing: 14) {
                        BrandLogoView(size: 74, animated: true)
                            .scaleEffect(appeared ? 1 : 0.82)
                            .opacity(appeared ? 1 : 0)

                        VStack(spacing: 6) {
                            Text("PROSPECTRA")
                                .font(.system(size: 28, weight: .bold, design: .rounded))
                                .tracking(2.5)
                                .foregroundStyle(ProspectraPalette.textPrimary)

                            Text("BY MHIDE  ·  CLIENT INTELLIGENCE")
                                .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                .tracking(2.2)
                                .foregroundStyle(ProspectraPalette.textSecondary)
                        }
                        .offset(y: appeared ? 0 : 10)
                        .opacity(appeared ? 1 : 0)
                    }

                    // Main Auth Card
                    VStack(spacing: 18) {
                        // Sliding Cloud vs Local Mac segmented switch
                        HStack(spacing: 6) {
                            modePill(
                                title: "Render Cloud",
                                icon: "cloud.fill",
                                active: !isLocalSelected
                            ) {
                                Haptics.tap()
                                withAnimation(.spring(response: 0.34, dampingFraction: 0.76)) {
                                    serverURL = APIClient.defaultBaseURL
                                    errorMessage = nil
                                }
                            }
                            modePill(
                                title: "Local Mac",
                                icon: "laptopcomputer",
                                active: isLocalSelected
                            ) {
                                Haptics.tap()
                                withAnimation(.spring(response: 0.34, dampingFraction: 0.76)) {
                                    serverURL = "http://127.0.0.1:8000"
                                    passcode = ""
                                    errorMessage = nil
                                }
                            }
                        }
                        .padding(4)
                        .background(Capsule().fill(ProspectraPalette.surfaceHigh))

                        // Server URL Field
                        VStack(alignment: .leading, spacing: 7) {
                            Text("ENDPOINT")
                                .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                .tracking(1.1)
                                .foregroundStyle(ProspectraPalette.textMuted)

                            HStack(spacing: 10) {
                                Image(systemName: isLocalSelected ? "bolt.horizontal.fill" : "globe")
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.cobalt)
                                    .contentTransition(.symbolEffect(.replace))
                                TextField("https://mhide-outreach-engine.onrender.com", text: $serverURL)
                                    .textInputAutocapitalization(.never)
                                    .autocorrectionDisabled()
                                    .keyboardType(.URL)
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 13)
                            .background(
                                RoundedRectangle(cornerRadius: 14, style: .continuous)
                                    .fill(ProspectraPalette.surfaceHigh)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                                            .strokeBorder(Color.white.opacity(0.06), lineWidth: 1)
                                    )
                            )
                        }

                        // Passcode Field
                        VStack(alignment: .leading, spacing: 7) {
                            Text(isLocalSelected ? "PASSCODE (OPTIONAL ON MAC)" : "CLOUD PASSCODE")
                                .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                                .tracking(1.1)
                                .foregroundStyle(ProspectraPalette.textMuted)

                            HStack(spacing: 10) {
                                Image(systemName: "lock.fill")
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.cobalt)
                                SecureField(isLocalSelected ? "Leave empty for Local Mac" : "Enter Render passcode", text: $passcode)
                                    .textInputAutocapitalization(.never)
                                    .autocorrectionDisabled()
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(ProspectraPalette.textPrimary)
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 13)
                            .background(
                                RoundedRectangle(cornerRadius: 14, style: .continuous)
                                    .fill(ProspectraPalette.surfaceHigh)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                                            .strokeBorder(Color.white.opacity(0.06), lineWidth: 1)
                                    )
                            )
                        }

                        if let errorMessage {
                            HStack(spacing: 8) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .font(.caption)
                                Text(errorMessage)
                                    .font(.system(size: 12.5, weight: .medium))
                            }
                            .foregroundStyle(ProspectraPalette.coral)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 4)
                            .transition(.opacity.combined(with: .move(edge: .top)))
                        }

                        // Primary Connect CTA with Metallic Sheen
                        Button {
                            connect()
                        } label: {
                            HStack(spacing: 8) {
                                if isLoading {
                                    ProgressView().tint(.white)
                                } else {
                                    Text("Connect Workspace")
                                        .font(.system(size: 15.5, weight: .semibold, design: .rounded))
                                    Image(systemName: "arrow.right")
                                        .font(.system(size: 14, weight: .bold))
                                }
                            }
                            .foregroundStyle(.white)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 15)
                            .background(
                                Capsule()
                                    .fill(ProspectraPalette.brandGradient)
                                    .overlay(MetallicSheenOverlay().clipShape(Capsule()))
                                    .shadow(color: ProspectraPalette.cobalt.opacity(0.45), radius: 14, x: 0, y: 8)
                            )
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isLoading)
                        .padding(.top, 4)
                    }
                    .designerCard(radius: 26, padding: 20)
                    .staggerEntrance(index: 1)

                    // Subtle feature footer
                    HStack(spacing: 18) {
                        footerItem(icon: "checkmark.shield.fill", label: "Keychain Encrypted")
                        footerItem(icon: "bolt.fill", label: "24/7 Cloud Sync")
                    }
                    .opacity(0.78)
                    .staggerEntrance(index: 2)

                    Spacer(minLength: 40)
                }
                .padding(.horizontal, 22)
            }
        }
        .onAppear {
            serverURL = api.baseURL
            withAnimation(.spring(response: 0.6, dampingFraction: 0.78)) {
                appeared = true
            }
        }
    }

    private func modePill(title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: icon)
                    .font(.system(size: 12, weight: .semibold))
                Text(title)
                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
            }
            .foregroundStyle(active ? .white : ProspectraPalette.textSecondary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background {
                if active {
                    Capsule()
                        .fill(ProspectraPalette.cobalt)
                        .matchedGeometryEffect(id: "login_mode", in: modeNS)
                }
            }
        }
        .buttonStyle(.plain)
    }

    private func footerItem(icon: String, label: String) -> some View {
        HStack(spacing: 5) {
            Image(systemName: icon)
                .font(.system(size: 11))
                .foregroundStyle(ProspectraPalette.cobalt)
            Text(label)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(ProspectraPalette.textSecondary)
        }
    }

    private func connect() {
        Haptics.impact()
        isLoading = true
        withAnimation { errorMessage = nil }
        Task {
            do {
                try await api.signIn(url: serverURL, passcode: passcode)
                Haptics.success()
            } catch {
                Haptics.error()
                withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                    errorMessage = error.localizedDescription
                }
            }
            isLoading = false
        }
    }
}
