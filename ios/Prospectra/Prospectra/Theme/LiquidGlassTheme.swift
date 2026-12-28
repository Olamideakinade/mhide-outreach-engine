import SwiftUI
import UIKit

// MARK: - Luxury Obsidian & Electric Cobalt Design System
// Inspired by Revolut Ultra, Apple Wallet, Linear, and Mercury.
// Rich 60fps GPU-friendly motion — zero heavy software blur.

enum ProspectraPalette {
    // Surfaces
    static let canvas       = Color(red: 0.031, green: 0.035, blue: 0.051) // #08090D
    static let surface      = Color(red: 0.071, green: 0.082, blue: 0.118) // #12151E
    static let surfaceHigh  = Color(red: 0.102, green: 0.118, blue: 0.169) // #1A1E2B
    static let hairlineTop  = Color.white.opacity(0.12)
    static let hairlineBot  = Color.white.opacity(0.025)

    // Primary Brand Accent (Apple Electric Cobalt + Ice Cyan)
    static let cobalt       = Color(red: 0.184, green: 0.482, blue: 1.000) // #2F7BFF
    static let ice          = Color(red: 0.220, green: 0.741, blue: 0.973) // #38BDF8

    // Semantic Accents (Refined & Harmonious)
    static let emerald      = Color(red: 0.063, green: 0.725, blue: 0.506) // #10B981
    static let amber        = Color(red: 0.961, green: 0.620, blue: 0.043) // #F59E0B
    static let coral        = Color(red: 0.957, green: 0.247, blue: 0.369) // #F43F5E

    // Typography
    static let textPrimary   = Color(red: 0.973, green: 0.980, blue: 0.988) // #F8FAFC
    static let textSecondary = Color(red: 0.557, green: 0.588, blue: 0.659) // #8E96A8
    static let textMuted     = Color(red: 0.322, green: 0.353, blue: 0.427) // #525A6D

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

// MARK: - Quiet Studio Backdrop with Subtle Breathing Top Light (60fps)

struct ProspectraBackdrop: View {
    @State private var breathe = false

    var body: some View {
        ZStack(alignment: .top) {
            ProspectraPalette.canvas
            RadialGradient(
                colors: [
                    ProspectraPalette.cobalt.opacity(breathe ? 0.19 : 0.11),
                    ProspectraPalette.ice.opacity(breathe ? 0.06 : 0.02),
                    .clear
                ],
                center: .top,
                startRadius: 10,
                endRadius: 400
            )
            .frame(height: 440)
            .allowsHitTesting(false)
            .onAppear {
                withAnimation(.easeInOut(duration: 3.6).repeatForever(autoreverses: true)) {
                    breathe = true
                }
            }
        }
        .ignoresSafeArea()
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
                                .fill(ProspectraPalette.cobalt.opacity(0.28))
                                .overlay(
                                    Capsule()
                                        .strokeBorder(ProspectraPalette.ice.opacity(0.45), lineWidth: 1)
                                )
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
