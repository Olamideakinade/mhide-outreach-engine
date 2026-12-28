import SwiftUI
import UIKit

// MARK: - Luxury Obsidian & Electric Cobalt Design System
// Inspired by Revolut Ultra, Apple Wallet, Linear, and Mercury.
// Rich 60fps GPU-friendly motion — zero heavy software blur.

enum ProspectraPalette {
    // Surfaces — Deeper Velvet Obsidian & Luminous Frosted Slate
    static let canvas       = Color(red: 0.024, green: 0.027, blue: 0.043) // #06070B
    static let surface      = Color(red: 0.063, green: 0.075, blue: 0.114) // #10131D
    static let surfaceHigh  = Color(red: 0.098, green: 0.118, blue: 0.176) // #191E2D
    static let hairlineTop  = Color.white.opacity(0.15)
    static let hairlineBot  = Color.white.opacity(0.03)

    // Primary Brand Accent — Radiant Sapphire to Luminous Aqua
    static let cobalt       = Color(red: 0.231, green: 0.510, blue: 0.965) // #3B82F6
    static let ice          = Color(red: 0.024, green: 0.714, blue: 0.831) // #06B6D4

    // Semantic Accents — Rich, Vibrant, Harmonious
    static let emerald      = Color(red: 0.063, green: 0.780, blue: 0.545) // #10C78B
    static let amber        = Color(red: 0.980, green: 0.680, blue: 0.090) // #FAAD17
    static let coral        = Color(red: 0.984, green: 0.325, blue: 0.435) // #FB536F

    // Typography
    static let textPrimary   = Color(red: 0.976, green: 0.984, blue: 0.996) // #F9FBFE
    static let textSecondary = Color(red: 0.580, green: 0.624, blue: 0.710) // #949FB5
    static let textMuted     = Color(red: 0.345, green: 0.384, blue: 0.471) // #586278

    // Signature Gradients
    static let brandGradient = LinearGradient(
        colors: [cobalt, ice],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )

    static let borderGradient = LinearGradient(
        colors: [hairlineTop, hairlineBot],
        startPoint: .top,
        endPoint: .bottom
    )
}

// MARK: - Animated Dual-Aura Studio Backdrop (Zero Blur, 60fps GPU-Native)

struct ProspectraBackdrop: View {
    @State private var drift = false

    var body: some View {
        ZStack(alignment: .top) {
            ProspectraPalette.canvas

            // Left-drifting Sapphire aura
            RadialGradient(
                colors: [
                    ProspectraPalette.cobalt.opacity(drift ? 0.24 : 0.14),
                    .clear
                ],
                center: .topLeading,
                startRadius: 10,
                endRadius: 390
            )
            .frame(height: 460)
            .offset(x: drift ? 28 : -18, y: drift ? 10 : -10)
            .allowsHitTesting(false)

            // Right-drifting Aqua-Emerald aura
            RadialGradient(
                colors: [
                    ProspectraPalette.ice.opacity(drift ? 0.18 : 0.09),
                    ProspectraPalette.emerald.opacity(0.04),
                    .clear
                ],
                center: .topTrailing,
                startRadius: 10,
                endRadius: 360
            )
            .frame(height: 440)
            .offset(x: drift ? -24 : 18, y: drift ? -8 : 14)
            .allowsHitTesting(false)
        }
        .ignoresSafeArea()
        .onAppear {
            withAnimation(.easeInOut(duration: 4.5).repeatForever(autoreverses: true)) {
                drift = true
            }
        }
    }
}

// MARK: - Live Sonar Pulse Dot

struct LivePulseDot: View {
    let color: Color
    var size: CGFloat = 7
    @State private var pulsing = false

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(pulsing ? 0 : 0.7), lineWidth: 1.5)
                .frame(width: size, height: size)
                .scaleEffect(pulsing ? 2.5 : 1.0)
            Circle()
                .fill(color)
                .frame(width: size, height: size)
        }
        .onAppear {
            withAnimation(.easeOut(duration: 1.6).repeatForever(autoreverses: false)) {
                pulsing = true
            }
        }
    }
}

// MARK: - Dual-Arc Rotating Orbital Radar Ring (60fps GPU-native)

struct OrbitalRadarRing: View {
    var size: CGFloat = 34
    var color: Color = ProspectraPalette.ice
    @State private var spin = false

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(0.14), lineWidth: 2)
            Circle()
                .trim(from: 0.0, to: 0.34)
                .stroke(
                    LinearGradient(colors: [color, color.opacity(0.05)], startPoint: .leading, endPoint: .trailing),
                    style: StrokeStyle(lineWidth: 2.2, lineCap: .round)
                )
                .rotationEffect(.degrees(spin ? 360 : 0))
            Circle()
                .trim(from: 0.52, to: 0.74)
                .stroke(
                    ProspectraPalette.cobalt.opacity(0.75),
                    style: StrokeStyle(lineWidth: 1.8, lineCap: .round)
                )
                .rotationEffect(.degrees(spin ? -360 : 0))
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.linear(duration: 2.6).repeatForever(autoreverses: false)) {
                spin = true
            }
        }
    }
}

// MARK: - Animated Circular Quota Ring Gauge

struct AnimatedRingGauge: View {
    let progress: Double
    var size: CGFloat = 56
    var lineWidth: CGFloat = 5.5
    var accent: Color = ProspectraPalette.ice
    @State private var animatedProgress: Double = 0

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.12), lineWidth: lineWidth)
            Circle()
                .trim(from: 0, to: max(0.04, min(animatedProgress, 1.0)))
                .stroke(
                    LinearGradient(colors: [ProspectraPalette.cobalt, accent], startPoint: .topLeading, endPoint: .bottomTrailing),
                    style: StrokeStyle(lineWidth: lineWidth, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
            Text("\(Int(round(min(progress, 1.0) * 100)))%")
                .font(.system(size: size * 0.24, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
                .contentTransition(.numericText())
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.spring(response: 0.9, dampingFraction: 0.78).delay(0.12)) {
                animatedProgress = progress
            }
        }
        .onChange(of: progress) { _, newValue in
            withAnimation(.spring(response: 0.7, dampingFraction: 0.8)) {
                animatedProgress = newValue
            }
        }
    }
}

// MARK: - Metallic Light Sheen Sweep (Apple Card / Revolut Metal feel)

struct MetallicSheenOverlay: View {
    @State private var phase: CGFloat = -1.2

    var body: some View {
        GeometryReader { geo in
            LinearGradient(
                colors: [.clear, Color.white.opacity(0.11), Color.white.opacity(0.02), .clear],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            .frame(width: geo.size.width * 0.55)
            .rotationEffect(.degrees(22))
            .offset(x: phase * geo.size.width)
            .onAppear {
                withAnimation(.easeInOut(duration: 2.2).delay(0.8).repeatForever(autoreverses: false)) {
                    phase = 1.8
                }
            }
        }
        .clipped()
        .allowsHitTesting(false)
    }
}

// MARK: - Lightweight GPU Particle Sparkle Burst (Approve / Action Celebration)

struct SparkleBurstOverlay: View {
    let trigger: Int
    @State private var animating = false

    private let colors: [Color] = [
        ProspectraPalette.cobalt,
        ProspectraPalette.ice,
        ProspectraPalette.emerald,
        .white
    ]

    var body: some View {
        ZStack {
            ForEach(0..<14, id: \.self) { i in
                let angle = Double(i) * (360.0 / 14.0) * .pi / 180.0
                let radius: CGFloat = animating ? CGFloat(68 + (i % 3) * 26) : 4
                Circle()
                    .fill(colors[i % colors.count])
                    .frame(width: CGFloat(5 + (i % 3) * 2), height: CGFloat(5 + (i % 3) * 2))
                    .offset(
                        x: cos(angle) * radius,
                        y: sin(angle) * radius
                    )
                    .scaleEffect(animating ? 0.15 : 1.1)
                    .opacity(animating ? 0 : 0.95)
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            animating = false
            withAnimation(.spring(response: 0.62, dampingFraction: 0.72)) {
                animating = true
            }
        }
        .opacity(trigger == 0 ? 0 : 1)
    }
}

// MARK: - Designer Elevated Card Modifier

struct DesignerCardModifier: ViewModifier {
    var radius: CGFloat = 22
    var padding: CGFloat = 18
    var accent: Color? = nil

    func body(content: Content) -> some View {
        content
            .padding(padding)
            .background(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .fill(ProspectraPalette.surface)
                    .overlay(
                        RoundedRectangle(cornerRadius: radius, style: .continuous)
                            .strokeBorder(
                                accent != nil
                                    ? LinearGradient(colors: [accent!.opacity(0.38), accent!.opacity(0.08)], startPoint: .topLeading, endPoint: .bottomTrailing)
                                    : ProspectraPalette.borderGradient,
                                lineWidth: 1
                            )
                    )
                    .shadow(color: Color.black.opacity(0.32), radius: 14, x: 0, y: 8)
            )
    }
}

extension View {
    func designerCard(radius: CGFloat = 22, padding: CGFloat = 18, accent: Color? = nil) -> some View {
        modifier(DesignerCardModifier(radius: radius, padding: padding, accent: accent))
    }

    func staggerEntrance(index: Int) -> some View {
        modifier(StaggerEntranceModifier(index: index))
    }
}

// MARK: - Spring Stagger Entrance

struct StaggerEntranceModifier: ViewModifier {
    let index: Int
    @State private var shown = false

    func body(content: Content) -> some View {
        content
            .opacity(shown ? 1 : 0)
            .offset(y: shown ? 0 : 18)
            .scaleEffect(shown ? 1 : 0.97)
            .onAppear {
                guard !shown else { return }
                let delay = min(Double(index) * 0.055, 0.32)
                withAnimation(.spring(response: 0.48, dampingFraction: 0.78).delay(delay)) {
                    shown = true
                }
            }
    }
}

// MARK: - Tactile Press Button Style

struct TactileButtonStyle: ButtonStyle {
    var scale: CGFloat = 0.95
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? scale : 1.0)
            .opacity(configuration.isPressed ? 0.92 : 1.0)
            .animation(.spring(response: 0.24, dampingFraction: 0.65), value: configuration.isPressed)
    }
}

// MARK: - Sculpted Brand Emblem with Optional Gentle Float

struct BrandLogoView: View {
    var size: CGFloat = 44
    var animated: Bool = false
    @State private var floating = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [
                            Color(red: 0.11, green: 0.14, blue: 0.22),
                            Color(red: 0.06, green: 0.08, blue: 0.13)
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                        .strokeBorder(
                            LinearGradient(
                                colors: [ProspectraPalette.ice.opacity(0.75), ProspectraPalette.cobalt.opacity(0.2)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            ),
                            lineWidth: 1.2
                        )
                )
                .shadow(color: ProspectraPalette.cobalt.opacity(floating ? 0.42 : 0.24), radius: floating ? 18 : 10, x: 0, y: 6)

            Image(systemName: "paperplane.fill")
                .font(.system(size: size * 0.42, weight: .semibold))
                .foregroundStyle(ProspectraPalette.brandGradient)
                .rotationEffect(.degrees(floating ? -4 : -10))
        }
        .frame(width: size, height: size)
        .offset(y: (animated && floating) ? -4 : 0)
        .onAppear {
            guard animated else { return }
            withAnimation(.easeInOut(duration: 2.6).repeatForever(autoreverses: true)) {
                floating = true
            }
        }
    }
}

// MARK: - Deterministic Luxury Business Monogram Avatar

struct BrandAvatarView: View {
    let name: String
    var size: CGFloat = 42

    private static let gradients: [[Color]] = [
        [Color(red: 0.18, green: 0.48, blue: 1.00), Color(red: 0.10, green: 0.28, blue: 0.72)], // Cobalt
        [Color(red: 0.08, green: 0.65, blue: 0.56), Color(red: 0.04, green: 0.40, blue: 0.42)], // Teal
        [Color(red: 0.22, green: 0.66, blue: 0.94), Color(red: 0.12, green: 0.36, blue: 0.68)], // Ocean
        [Color(red: 0.88, green: 0.54, blue: 0.12), Color(red: 0.64, green: 0.32, blue: 0.08)], // Amber
        [Color(red: 0.86, green: 0.26, blue: 0.38), Color(red: 0.58, green: 0.14, blue: 0.26)], // Rose
        [Color(red: 0.32, green: 0.40, blue: 0.56), Color(red: 0.18, green: 0.23, blue: 0.34)], // Titanium
    ]

    private var initials: String {
        let parts = name.split(separator: " ").filter { !$0.isEmpty }
        if parts.count >= 2 {
            return String(parts[0].prefix(1) + parts[1].prefix(1)).uppercased()
        }
        return String(name.prefix(2)).uppercased()
    }

    private var palette: [Color] {
        let hash = abs(name.unicodeScalars.reduce(0) { ($0 &* 31) &+ Int($1.value) })
        return Self.gradients[hash % Self.gradients.count]
    }

    var body: some View {
        ZStack {
            Circle()
                .fill(LinearGradient(colors: palette, startPoint: .topLeading, endPoint: .bottomTrailing))
                .overlay(
                    Circle()
                        .strokeBorder(Color.white.opacity(0.16), lineWidth: 1)
                )
            Text(initials.isEmpty ? "PR" : initials)
                .font(.system(size: size * 0.36, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
        }
        .frame(width: size, height: size)
    }
}

// MARK: - Refined Status Pill

struct PillTag: View {
    let text: String
    let color: Color
    var filled: Bool = false

    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: .semibold, design: .rounded))
            .tracking(0.3)
            .foregroundStyle(filled ? Color.white : color)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(
                Capsule()
                    .fill(filled ? color : color.opacity(0.14))
                    .overlay(
                        Capsule()
                            .strokeBorder(color.opacity(filled ? 0 : 0.26), lineWidth: 0.8)
                    )
            )
    }
}

// MARK: - Sleek Floating Capsule Navigation Dock with Symbol Bounce

struct FloatingCapsuleDock: View {
    @Binding var selectedTab: Int
    var queueBadge: Int = 0
    var inboxBadge: Int = 0
    @Namespace private var dockNS

    private struct TabDef {
        let index: Int
        let title: String
        let icon: String
    }

    private let tabs: [TabDef] = [
        .init(index: 0, title: "Pulse",   icon: "chart.xyaxis.line"),
        .init(index: 1, title: "Queue",   icon: "rectangle.stack.fill"),
        .init(index: 2, title: "Leads",   icon: "person.2.fill"),
        .init(index: 3, title: "Inbox",   icon: "tray.fill"),
        .init(index: 4, title: "Control", icon: "slider.horizontal.3")
    ]

    var body: some View {
        HStack(spacing: 4) {
            ForEach(tabs, id: \.index) { tab in
                let isSelected = selectedTab == tab.index
                let badge = tab.index == 1 ? queueBadge : (tab.index == 3 ? inboxBadge : 0)

                Button {
                    guard selectedTab != tab.index else { return }
                    Haptics.tap()
                    withAnimation(.spring(response: 0.34, dampingFraction: 0.72)) {
                        selectedTab = tab.index
                    }
                } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: tab.icon)
                                .font(.system(size: 16, weight: isSelected ? .semibold : .medium))
                                .foregroundStyle(isSelected ? .white : ProspectraPalette.textSecondary)
                                .symbolEffect(.bounce, value: isSelected)
                                .scaleEffect(isSelected ? 1.08 : 1.0)

                            if badge > 0 {
                                Circle()
                                    .fill(ProspectraPalette.coral)
                                    .frame(width: 7, height: 7)
                                    .offset(x: 5, y: -3)
                            }
                        }

                        Text(tab.title)
                            .font(.system(size: 9.5, weight: isSelected ? .semibold : .medium))
                            .foregroundStyle(isSelected ? .white : ProspectraPalette.textMuted)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background {
                        if isSelected {
                            Capsule()
                                .fill(ProspectraPalette.brandGradient)
                                .shadow(color: ProspectraPalette.cobalt.opacity(0.45), radius: 10, x: 0, y: 4)
                                .matchedGeometryEffect(id: "dock_pill", in: dockNS)
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(
            Capsule()
                .fill(Color(red: 0.082, green: 0.094, blue: 0.133).opacity(0.95))
                .overlay(
                    Capsule()
                        .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 1)
                )
                .shadow(color: Color.black.opacity(0.55), radius: 22, x: 0, y: 12)
        )
        .padding(.horizontal, 18)
        .padding(.bottom, 6)
    }
}

// MARK: - Shimmer Skeleton

struct ShimmerCard: View {
    var height: CGFloat = 104
    @State private var pulse = false

    var body: some View {
        RoundedRectangle(cornerRadius: 22, style: .continuous)
            .fill(ProspectraPalette.surface)
            .frame(height: height)
            .overlay(MetallicSheenOverlay().clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous)))
            .opacity(pulse ? 0.5 : 0.92)
            .onAppear {
                withAnimation(.easeInOut(duration: 0.95).repeatForever(autoreverses: true)) {
                    pulse = true
                }
            }
    }
}

// MARK: - Live Animated 4-Bar Engine Waveform (Dynamic Island Signature)

struct LiveWaveformBars: View {
    var color: Color = ProspectraPalette.ice
    var height: CGFloat = 14
    @State private var animate = false

    private let factors: [CGFloat] = [0.42, 0.95, 0.62, 0.84]
    private let altFactors: [CGFloat] = [0.88, 0.36, 0.96, 0.48]

    var body: some View {
        HStack(spacing: 2.2) {
            ForEach(0..<4, id: \.self) { idx in
                Capsule()
                    .fill(idx % 2 == 0 ? color : ProspectraPalette.cobalt)
                    .frame(
                        width: 2.6,
                        height: max(4, height * (animate ? altFactors[idx] : factors[idx]))
                    )
                    .animation(
                        .easeInOut(duration: 0.55 + Double(idx) * 0.14).repeatForever(autoreverses: true),
                        value: animate
                    )
            }
        }
        .frame(height: height)
        .onAppear { animate = true }
    }
}

// MARK: - Spectacular Interactive Morphing Dynamic Island HUD

struct DynamicIslandHUD: View {
    @EnvironmentObject var api: APIClient
    @Binding var selectedTab: Int
    @State private var expanded = false
    @State private var tickerIndex = 0
    @State private var busyBtn: String?

    private let tickerTimer = Timer.publish(every: 3.4, on: .main, in: .common).autoconnect()

    private var sentToday: Int { api.latestOverview?.status.sentToday ?? 0 }
    private var dailyCap: Int { max(api.latestOverview?.status.dailyCap ?? 15, 1) }
    private var capReached: Bool { sentToday >= dailyCap }
    private var isPaused: Bool { api.latestOverview?.status.globalPause ?? false }

    private var tickerMessages: [String] {
        if let alert = api.islandAlert { return [alert] }
        if isPaused { return ["ENGINE PAUSED"] }
        if capReached {
            return [
                "TURBO GLOBAL SEARCH",
                "CN · DE · ES · JP · UAE",
                "WHATSAPP & RADAR LIVE"
            ]
        }
        return [
            "AUTOPILOT HUNTING 24/7",
            "GLOBAL · CN · DE · ES · US",
            "LIVE CLOUD SYNC ON"
        ]
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                if expanded {
                    expandedIsland
                        .transition(.asymmetric(
                            insertion: .scale(scale: 0.72, anchor: .top).combined(with: .opacity),
                            removal: .scale(scale: 0.78, anchor: .top).combined(with: .opacity)
                        ))
                } else {
                    compactIsland
                        .transition(.scale(scale: 0.9, anchor: .top).combined(with: .opacity))
                }
            }
            .animation(.spring(response: 0.42, dampingFraction: 0.74), value: expanded)
            .animation(.spring(response: 0.35, dampingFraction: 0.8), value: api.islandAlert)
        }
        .onReceive(tickerTimer) { _ in
            guard !expanded else { return }
            withAnimation(.easeInOut(duration: 0.35)) {
                tickerIndex = (tickerIndex + 1) % max(tickerMessages.count, 1)
            }
        }
    }

    // Compact Morphing Pill right beneath the iPhone Dynamic Island
    private var compactIsland: some View {
        let accent: Color = api.islandAlert != nil
            ? ProspectraPalette.emerald
            : (isPaused ? ProspectraPalette.amber : (capReached ? ProspectraPalette.emerald : ProspectraPalette.ice))

        return Button {
            Haptics.impact()
            withAnimation(.spring(response: 0.42, dampingFraction: 0.72)) {
                expanded = true
            }
        } label: {
            HStack(spacing: 10) {
                if api.isLiveSyncing {
                    OrbitalRadarRing(size: 16, color: ProspectraPalette.ice)
                } else {
                    LiveWaveformBars(color: accent, height: 13)
                }

                Text(tickerMessages[tickerIndex % max(tickerMessages.count, 1)])
                    .font(.system(size: 10.5, weight: .bold, design: .rounded))
                    .tracking(0.8)
                    .foregroundStyle(.white)
                    .lineLimit(1)
                    .contentTransition(.numericText())

                Spacer(minLength: 4)

                HStack(spacing: 5) {
                    Text("\(sentToday)/\(dailyCap)")
                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                        .foregroundStyle(accent)
                        .contentTransition(.numericText())
                    LivePulseDot(color: accent, size: 6)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .frame(maxWidth: api.islandAlert != nil ? 310 : 262)
            .background(
                Capsule()
                    .fill(Color.black.opacity(0.95))
                    .overlay(
                        Capsule()
                            .strokeBorder(
                                LinearGradient(
                                    colors: [accent.opacity(0.65), ProspectraPalette.cobalt.opacity(0.25)],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                ),
                                lineWidth: 1.1
                            )
                    )
                    .shadow(color: accent.opacity(0.28), radius: 14, x: 0, y: 6)
            )
        }
        .buttonStyle(TactileButtonStyle(scale: 0.96))
    }

    // Expanded Live Dynamic Island Control Center
    private var expandedIsland: some View {
        let ov = api.latestOverview
        let accent: Color = isPaused ? ProspectraPalette.amber : (capReached ? ProspectraPalette.emerald : ProspectraPalette.ice)

        return VStack(spacing: 14) {
            // Top bar
            HStack(spacing: 10) {
                ZStack {
                    OrbitalRadarRing(size: 32, color: accent)
                    LiveWaveformBars(color: accent, height: 12)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text("PROSPECTRA DYNAMIC ENGINE")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .tracking(1.1)
                        .foregroundStyle(.white)
                    Text(capReached ? "Turbo After-Cap Global Deep Search ON" : "Hunting Worldwide · CN · DE · ES · FR · JP · US")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .lineLimit(1)
                }

                Spacer()

                Button {
                    Haptics.tap()
                    withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                        expanded = false
                    }
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(ProspectraPalette.textSecondary)
                        .frame(width: 26, height: 26)
                        .background(Circle().fill(Color.white.opacity(0.1)))
                }
                .buttonStyle(.plain)
            }

            // Live 4-Metric Mini Telemetry Bar
            HStack(spacing: 8) {
                islandStat(label: "SENT", value: "\(sentToday)/\(dailyCap)", color: accent)
                islandStat(label: "HOT", value: "\(ov?.funnel.hot ?? 0)", color: ProspectraPalette.coral)
                islandStat(label: "QUEUE", value: "\(ov?.funnel.draftsWaiting ?? 0)", color: ProspectraPalette.amber)
                islandStat(label: "REPLIES", value: "\(ov?.funnel.replied ?? 0)", color: ProspectraPalette.emerald)
            }

            // 3 Quick Island Actions
            HStack(spacing: 8) {
                islandActionBtn(title: "Run Cycle", icon: "bolt.fill", color: ProspectraPalette.cobalt, key: "cycle") {
                    try await api.runAutopilotNow()
                    _ = try? await api.fetchOverview()
                    api.flashIsland("⚡ AUTOPILOT CYCLE FIRED")
                }

                islandActionBtn(title: "Scan Buyers", icon: "scope", color: ProspectraPalette.emerald, key: "radar") {
                    try await api.triggerRadarScan()
                    api.flashIsland("🎯 GLOBAL BUYER RADAR UPDATED")
                }

                islandActionBtn(title: "Sync", icon: "arrow.triangle.2.circlepath", color: ProspectraPalette.surfaceHigh, key: "sync") {
                    _ = try await api.fetchOverview()
                    api.flashIsland("✓ LIVE CLOUD SYNCED")
                }
            }
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 30, style: .continuous)
                .fill(Color(red: 0.04, green: 0.045, blue: 0.068).opacity(0.98))
                .overlay(
                    RoundedRectangle(cornerRadius: 30, style: .continuous)
                        .strokeBorder(
                            LinearGradient(
                                colors: [accent.opacity(0.6), ProspectraPalette.cobalt.opacity(0.22)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            ),
                            lineWidth: 1.2
                        )
                )
                .shadow(color: Color.black.opacity(0.75), radius: 28, x: 0, y: 14)
        )
        .padding(.horizontal, 14)
    }

    private func islandStat(label: String, value: String, color: Color) -> some View {
        VStack(spacing: 2) {
            Text(value)
                .font(.system(size: 14, weight: .bold, design: .rounded))
                .foregroundStyle(color)
                .contentTransition(.numericText())
            Text(label)
                .font(.system(size: 8.5, weight: .bold, design: .rounded))
                .tracking(0.8)
                .foregroundStyle(ProspectraPalette.textMuted)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 7)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color.white.opacity(0.05))
        )
    }

    private func islandActionBtn(
        title: String,
        icon: String,
        color: Color,
        key: String,
        work: @escaping () async throws -> Void
    ) -> some View {
        Button {
            Haptics.impact()
            busyBtn = key
            Task {
                try? await work()
                Haptics.success()
                busyBtn = nil
                withAnimation(.spring(response: 0.36, dampingFraction: 0.78)) {
                    expanded = false
                }
            }
        } label: {
            HStack(spacing: 5) {
                if busyBtn == key {
                    ProgressView().scaleEffect(0.7).tint(.white)
                } else {
                    Image(systemName: icon)
                        .font(.system(size: 11, weight: .bold))
                }
                Text(title)
                    .font(.system(size: 11.5, weight: .semibold, design: .rounded))
            }
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background(Capsule().fill(color))
        }
        .buttonStyle(TactileButtonStyle())
        .disabled(busyBtn != nil)
    }
}

// MARK: - Apple-Intelligence Style Orbiting Rim Glow (Zero Blur, 60fps GPU)

struct OrbitingRimGlow: View {
    var cornerRadius: CGFloat = 26
    var lineWidth: CGFloat = 1.6
    @State private var angle: Double = 0

    var body: some View {
        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            .strokeBorder(
                AngularGradient(
                    gradient: Gradient(colors: [
                        ProspectraPalette.cobalt.opacity(0.15),
                        ProspectraPalette.ice.opacity(0.95),
                        ProspectraPalette.emerald.opacity(0.75),
                        ProspectraPalette.cobalt.opacity(0.25),
                        Color.white.opacity(0.06),
                        ProspectraPalette.cobalt.opacity(0.15)
                    ]),
                    center: .center,
                    angle: .degrees(angle)
                ),
                lineWidth: lineWidth
            )
            .allowsHitTesting(false)
            .onAppear {
                withAnimation(.linear(duration: 4.2).repeatForever(autoreverses: false)) {
                    angle = 360
                }
            }
    }
}

// MARK: - Live Global Markets Ticker Marquee (Robinhood / Bloomberg Feel)

struct LiveMarketsTicker: View {
    let items: [String]
    @State private var offsetX: CGFloat = 0

    var body: some View {
        let singleRow = HStack(spacing: 18) {
            ForEach(items, id: \.self) { label in
                HStack(spacing: 6) {
                    Circle()
                        .fill(ProspectraPalette.emerald)
                        .frame(width: 5, height: 5)
                    Text(label)
                        .font(.system(size: 10, weight: .bold, design: .rounded))
                        .tracking(1.0)
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }
            }
        }

        GeometryReader { geo in
            HStack(spacing: 18) {
                singleRow
                singleRow
            }
            .fixedSize(horizontal: true, vertical: false)
            .offset(x: offsetX)
            .onAppear {
                offsetX = 0
                withAnimation(.linear(duration: 22).repeatForever(autoreverses: false)) {
                    offsetX = -max(geo.size.width * 1.4, 520)
                }
            }
        }
        .frame(height: 24)
        .clipped()
        .padding(.horizontal, 12)
        .background(
            Capsule()
                .fill(ProspectraPalette.surface.opacity(0.85))
                .overlay(Capsule().strokeBorder(Color.white.opacity(0.07), lineWidth: 0.8))
        )
    }
}

// MARK: - Cinematic Launch Splash Reveal

struct ProspectraSplashOverlay: View {
    @Binding var isShowing: Bool
    @State private var expandRing = false
    @State private var logoReady = false

    var body: some View {
        ZStack {
            ProspectraPalette.canvas.ignoresSafeArea()

            // Expanding luminous sapphire shockwave ring
            Circle()
                .strokeBorder(
                    LinearGradient(
                        colors: [ProspectraPalette.ice.opacity(0.85), ProspectraPalette.cobalt.opacity(0.1)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 2
                )
                .frame(width: 110, height: 110)
                .scaleEffect(expandRing ? 3.2 : 0.7)
                .opacity(expandRing ? 0 : 0.9)

            VStack(spacing: 16) {
                BrandLogoView(size: 82)
                    .scaleEffect(logoReady ? 1.0 : 0.65)
                    .opacity(logoReady ? 1 : 0)

                VStack(spacing: 5) {
                    Text("PROSPECTRA")
                        .font(.system(size: 26, weight: .bold, design: .rounded))
                        .tracking(4.0)
                        .foregroundStyle(.white)
                    Text("BY MHIDE")
                        .font(.system(size: 10.5, weight: .bold, design: .rounded))
                        .tracking(3.2)
                        .foregroundStyle(ProspectraPalette.ice)
                }
                .offset(y: logoReady ? 0 : 12)
                .opacity(logoReady ? 1 : 0)
            }
        }
        .onAppear {
            withAnimation(.spring(response: 0.55, dampingFraction: 0.72)) {
                logoReady = true
            }
            withAnimation(.easeOut(duration: 0.95).delay(0.1)) {
                expandRing = true
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.05) {
                withAnimation(.easeInOut(duration: 0.38)) {
                    isShowing = false
                }
            }
        }
    }
}

// MARK: - Mini Animated Score Ring (for Lead Rows)

struct MiniScoreRing: View {
    let score: Int
    @State private var drawn = false

    private var color: Color {
        if score >= 75 { return ProspectraPalette.coral }
        if score >= 55 { return ProspectraPalette.amber }
        return ProspectraPalette.ice
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(0.16), lineWidth: 3)
            Circle()
                .trim(from: 0, to: drawn ? min(max(Double(score) / 100.0, 0.08), 1.0) : 0)
                .stroke(color, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text("\(score)")
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .foregroundStyle(ProspectraPalette.textPrimary)
        }
        .frame(width: 34, height: 34)
        .onAppear {
            withAnimation(.spring(response: 0.7, dampingFraction: 0.8)) {
                drawn = true
            }
        }
    }
}

// MARK: - Haptics

enum Haptics {
    static func tap() {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
    }
    static func impact() {
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
    }
    static func success() {
        UINotificationFeedbackGenerator().notificationOccurred(.success)
    }
    static func warning() {
        UINotificationFeedbackGenerator().notificationOccurred(.warning)
    }
    static func error() {
        UINotificationFeedbackGenerator().notificationOccurred(.error)
    }
}
