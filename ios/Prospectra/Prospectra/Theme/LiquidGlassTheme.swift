import SwiftUI
import UIKit

// MARK: - Pure Apple Monochrome + Real iOS 26 Liquid Glass Design System
// Clean, timeless, zero AI gradients, zero gimmicky moving borders, 60fps.

enum ProspectraPalette {
    // Pure Apple System Dark Surfaces (Zero background artifacts)
    static let canvas       = Color.black                                  // #000000
    static let surface      = Color(red: 0.086, green: 0.086, blue: 0.094) // #161618
    static let surfaceHigh  = Color(red: 0.133, green: 0.133, blue: 0.145) // #222225
    static let hairlineTop  = Color.white.opacity(0.11)
    static let hairlineBot  = Color.white.opacity(0.03)

    // Restrained, Classy Accents (Semantic Only — Never AI-ish)
    static let cobalt       = Color.white                                  // Primary crisp white CTA/tint
    static let ice          = Color(red: 0.78, green: 0.80, blue: 0.84)    // Brushed silver
    static let emerald      = Color(red: 0.188, green: 0.820, blue: 0.345) // Apple System Green
    static let amber        = Color(red: 1.000, green: 0.624, blue: 0.039) // Apple System Orange
    static let coral        = Color(red: 1.000, green: 0.271, blue: 0.227) // Apple System Red

    // Typography
    static let textPrimary   = Color.white
    static let textSecondary = Color(red: 0.557, green: 0.557, blue: 0.576) // #8E8E93
    static let textMuted     = Color(red: 0.388, green: 0.388, blue: 0.400) // #636366

    // Clean Monochrome Silver Gradient
    static let brandGradient = LinearGradient(
        colors: [Color.white, Color(white: 0.86)],
        startPoint: .top,
        endPoint: .bottom
    )

    static let borderGradient = LinearGradient(
        colors: [hairlineTop, hairlineBot],
        startPoint: .top,
        endPoint: .bottom
    )
}

// MARK: - Clean Solid Apple Black Backdrop (Zero Artifacts, Zero Lag)

struct ProspectraBackdrop: View {
    var body: some View {
        ProspectraPalette.canvas
            .ignoresSafeArea()
    }
}

// MARK: - Real iOS 26 Liquid Glass Helper (with UltraThinMaterial fallback)

struct LiquidGlassCapsuleModifier: ViewModifier {
    var interactive: Bool = true

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content
                .glassEffect(interactive ? .regular.interactive() : .regular, in: Capsule())
        } else {
            content
                .background(
                    Capsule()
                        .fill(.ultraThinMaterial)
                        .overlay(
                            Capsule()
                                .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 0.8)
                        )
                )
        }
    }
}

struct LiquidGlassCardModifier: ViewModifier {
    var radius: CGFloat = 22

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content
                .glassEffect(.regular, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
        } else {
            content
                .background(
                    RoundedRectangle(cornerRadius: radius, style: .continuous)
                        .fill(.ultraThinMaterial)
                        .overlay(
                            RoundedRectangle(cornerRadius: radius, style: .continuous)
                                .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 0.8)
                        )
                )
        }
    }
}

// MARK: - Clean Apple Elevated Card Modifier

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
                            .strokeBorder(ProspectraPalette.borderGradient, lineWidth: 0.9)
                    )
            )
    }
}

extension View {
    func designerCard(radius: CGFloat = 22, padding: CGFloat = 18, accent: Color? = nil) -> some View {
        modifier(DesignerCardModifier(radius: radius, padding: padding, accent: accent))
    }

    func liquidGlassCapsule(interactive: Bool = true) -> some View {
        modifier(LiquidGlassCapsuleModifier(interactive: interactive))
    }

    func liquidGlassCard(radius: CGFloat = 22) -> some View {
        modifier(LiquidGlassCardModifier(radius: radius))
    }

    func staggerEntrance(index: Int) -> some View {
        modifier(StaggerEntranceModifier(index: index))
    }
}

// MARK: - Fluid Spring Card Entrance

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
                let delay = min(Double(index) * 0.05, 0.28)
                withAnimation(.spring(response: 0.5, dampingFraction: 0.82).delay(delay)) {
                    shown = true
                }
            }
    }
}

// MARK: - Tactile Press Button Style

struct TactileButtonStyle: ButtonStyle {
    var scale: CGFloat = 0.96
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? scale : 1.0)
            .opacity(configuration.isPressed ? 0.88 : 1.0)
            .animation(.spring(response: 0.24, dampingFraction: 0.68), value: configuration.isPressed)
    }
}

// MARK: - Subtle Live Status Dot

struct LivePulseDot: View {
    let color: Color
    var size: CGFloat = 7
    @State private var pulsing = false

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(pulsing ? 0 : 0.55), lineWidth: 1.2)
                .frame(width: size, height: size)
                .scaleEffect(pulsing ? 2.2 : 1.0)
            Circle()
                .fill(color)
                .frame(width: size, height: size)
        }
        .onAppear {
            withAnimation(.easeOut(duration: 1.8).repeatForever(autoreverses: false)) {
                pulsing = true
            }
        }
    }
}

// MARK: - Minimalist Brand Emblem

struct BrandLogoView: View {
    var size: CGFloat = 44
    var animated: Bool = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(ProspectraPalette.surfaceHigh)
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                        .strokeBorder(Color.white.opacity(0.16), lineWidth: 1)
                )
            Image(systemName: "paperplane.fill")
                .font(.system(size: size * 0.42, weight: .semibold))
                .foregroundStyle(.white)
                .rotationEffect(.degrees(-8))
        }
        .frame(width: size, height: size)
    }
}

// MARK: - Clean Monochrome / Neutral Business Avatar

struct BrandAvatarView: View {
    let name: String
    var size: CGFloat = 42

    private static let tones: [[Color]] = [
        [Color(white: 0.24), Color(white: 0.14)],
        [Color(red: 0.18, green: 0.22, blue: 0.28), Color(red: 0.11, green: 0.13, blue: 0.17)],
        [Color(red: 0.22, green: 0.20, blue: 0.18), Color(red: 0.13, green: 0.12, blue: 0.11)],
        [Color(red: 0.16, green: 0.22, blue: 0.20), Color(red: 0.10, green: 0.14, blue: 0.13)],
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
        return Self.tones[hash % Self.tones.count]
    }

    var body: some View {
        ZStack {
            Circle()
                .fill(LinearGradient(colors: palette, startPoint: .topLeading, endPoint: .bottomTrailing))
                .overlay(Circle().strokeBorder(Color.white.opacity(0.14), lineWidth: 0.9))
            Text(initials.isEmpty ? "PR" : initials)
                .font(.system(size: size * 0.35, weight: .semibold, design: .rounded))
                .foregroundStyle(.white)
        }
        .frame(width: size, height: size)
    }
}

// MARK: - Clean Status Pill

struct PillTag: View {
    let text: String
    let color: Color
    var filled: Bool = false

    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: .semibold, design: .rounded))
            .tracking(0.2)
            .foregroundStyle(filled ? Color.black : color)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(
                Capsule()
                    .fill(filled ? color : color.opacity(0.14))
                    .overlay(
                        Capsule()
                            .strokeBorder(color.opacity(filled ? 0 : 0.24), lineWidth: 0.7)
                    )
            )
    }
}

// MARK: - Pure iOS 26 Liquid Glass Floating Dock (Zero Color, Pure Translucent Glass)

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
        HStack(spacing: 2) {
            ForEach(tabs, id: \.index) { tab in
                let isSelected = selectedTab == tab.index
                let badge = tab.index == 1 ? queueBadge : (tab.index == 3 ? inboxBadge : 0)

                Button {
                    guard selectedTab != tab.index else { return }
                    Haptics.tap()
                    withAnimation(.spring(response: 0.34, dampingFraction: 0.74)) {
                        selectedTab = tab.index
                    }
                } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: tab.icon)
                                .font(.system(size: 16.5, weight: isSelected ? .semibold : .regular))
                                .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.5))
                                .symbolEffect(.bounce, value: isSelected)
                                .scaleEffect(isSelected ? 1.06 : 1.0)

                            if badge > 0 {
                                Circle()
                                    .fill(ProspectraPalette.coral)
                                    .frame(width: 6.5, height: 6.5)
                                    .offset(x: 5, y: -3)
                            }
                        }

                        Text(tab.title)
                            .font(.system(size: 9.5, weight: isSelected ? .semibold : .medium))
                            .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.45))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background {
                        if isSelected {
                            Capsule()
                                .fill(Color.white.opacity(0.15))
                                .overlay(
                                    Capsule()
                                        .strokeBorder(Color.white.opacity(0.24), lineWidth: 0.8)
                                )
                                .matchedGeometryEffect(id: "dock_glass_pill", in: dockNS)
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .liquidGlassCapsule(interactive: true)
        .shadow(color: Color.black.opacity(0.45), radius: 20, x: 0, y: 10)
        .padding(.horizontal, 18)
        .padding(.bottom, 6)
    }
}

// MARK: - Animated Circular Quota Ring Gauge (Clean Silver-White / Emerald)

struct AnimatedRingGauge: View {
    let progress: Double
    var size: CGFloat = 54
    var lineWidth: CGFloat = 5
    var accent: Color = Color.white
    @State private var animatedProgress: Double = 0

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.12), lineWidth: lineWidth)
            Circle()
                .trim(from: 0, to: max(0.03, min(animatedProgress, 1.0)))
                .stroke(accent, style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text("\(Int(round(min(progress, 1.0) * 100)))%")
                .font(.system(size: size * 0.24, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
                .contentTransition(.numericText())
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.spring(response: 0.85, dampingFraction: 0.8).delay(0.1)) {
                animatedProgress = progress
            }
        }
        .onChange(of: progress) { _, newValue in
            withAnimation(.spring(response: 0.65, dampingFraction: 0.82)) {
                animatedProgress = newValue
            }
        }
    }
}

// MARK: - Mini Animated Score Ring (for Lead Rows)

struct MiniScoreRing: View {
    let score: Int
    @State private var drawn = false

    private var color: Color {
        if score >= 75 { return ProspectraPalette.emerald }
        if score >= 55 { return ProspectraPalette.amber }
        return Color.white.opacity(0.6)
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(0.16), lineWidth: 2.8)
            Circle()
                .trim(from: 0, to: drawn ? min(max(Double(score) / 100.0, 0.08), 1.0) : 0)
                .stroke(color, style: StrokeStyle(lineWidth: 2.8, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text("\(score)")
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
        }
        .frame(width: 34, height: 34)
        .onAppear {
            withAnimation(.spring(response: 0.65, dampingFraction: 0.82)) {
                drawn = true
            }
        }
    }
}

// MARK: - Subtle Sparkle Burst (on Approve)

struct SparkleBurstOverlay: View {
    let trigger: Int
    @State private var animating = false

    var body: some View {
        ZStack {
            ForEach(0..<12, id: \.self) { i in
                let angle = Double(i) * (360.0 / 12.0) * .pi / 180.0
                let radius: CGFloat = animating ? CGFloat(64 + (i % 3) * 22) : 4
                Circle()
                    .fill(i % 2 == 0 ? Color.white : ProspectraPalette.emerald)
                    .frame(width: CGFloat(4 + (i % 2) * 2), height: CGFloat(4 + (i % 2) * 2))
                    .offset(x: cos(angle) * radius, y: sin(angle) * radius)
                    .scaleEffect(animating ? 0.15 : 1.0)
                    .opacity(animating ? 0 : 0.9)
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            animating = false
            withAnimation(.spring(response: 0.55, dampingFraction: 0.74)) {
                animating = true
            }
        }
        .opacity(trigger == 0 ? 0 : 1)
    }
}

// MARK: - Clean Splash Reveal

struct ProspectraSplashOverlay: View {
    @Binding var isShowing: Bool
    @State private var logoReady = false

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            VStack(spacing: 14) {
                BrandLogoView(size: 76)
                    .scaleEffect(logoReady ? 1.0 : 0.78)
                    .opacity(logoReady ? 1 : 0)

                VStack(spacing: 4) {
                    Text("PROSPECTRA")
                        .font(.system(size: 24, weight: .bold, design: .rounded))
                        .tracking(3.6)
                        .foregroundStyle(.white)
                    Text("BY MHIDE")
                        .font(.system(size: 10, weight: .semibold, design: .rounded))
                        .tracking(2.8)
                        .foregroundStyle(ProspectraPalette.textSecondary)
                }
                .offset(y: logoReady ? 0 : 10)
                .opacity(logoReady ? 1 : 0)
            }
        }
        .onAppear {
            withAnimation(.spring(response: 0.5, dampingFraction: 0.78)) {
                logoReady = true
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) {
                withAnimation(.easeInOut(duration: 0.34)) {
                    isShowing = false
                }
            }
        }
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
            .opacity(pulse ? 0.45 : 0.9)
            .onAppear {
                withAnimation(.easeInOut(duration: 0.95).repeatForever(autoreverses: true)) {
                    pulse = true
                }
            }
    }
}

// MARK: - Compatibility Stubs (clean monochrome)

struct OrbitalRadarRing: View {
    var size: CGFloat = 24
    var color: Color = .white
    var body: some View {
        ProgressView().scaleEffect(size / 26).tint(color)
    }
}

struct LiveWaveformBars: View {
    var color: Color = .white
    var height: CGFloat = 12
    var body: some View {
        LivePulseDot(color: color, size: 6)
    }
}

struct MetallicSheenOverlay: View {
    var body: some View { EmptyView() }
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
