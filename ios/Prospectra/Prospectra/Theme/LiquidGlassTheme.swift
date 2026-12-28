import SwiftUI
import UIKit

// MARK: - Creative Color Gradients + Pure iOS 26 Liquid Glass Design System
// Clean obsidian canvas (zero background seams), pure clear Liquid Glass menu dock,
// tasteful jewel gradients in cards/charts/badges, and fluid 60fps Apple choreography.

enum ProspectraPalette {
    // Clean Solid Obsidian Canvas & Elevated Surfaces (Zero background artifacts)
    static let canvas       = Color(red: 0.020, green: 0.024, blue: 0.035) // #050609
    static let surface      = Color(red: 0.071, green: 0.082, blue: 0.110) // #12151C
    static let surfaceHigh  = Color(red: 0.114, green: 0.129, blue: 0.173) // #1D212C
    static let hairlineTop  = Color.white.opacity(0.13)
    static let hairlineBot  = Color.white.opacity(0.03)

    // Jewel & Ocean Accents (Zero cheap AI purple, zero harsh neon lime)
    static let sky          = Color(red: 0.055, green: 0.647, blue: 0.914) // #0EA5E9
    static let aqua         = Color(red: 0.176, green: 0.831, blue: 0.749) // #2DD4BF
    static let cobalt       = Color(red: 0.231, green: 0.510, blue: 0.965) // #3B82F6
    static let ice          = Color(red: 0.220, green: 0.741, blue: 0.973) // #38BDF8
    static let emerald      = Color(red: 0.063, green: 0.780, blue: 0.545) // #10C78B
    static let amber        = Color(red: 0.961, green: 0.620, blue: 0.043) // #F59E0B
    static let coral        = Color(red: 0.957, green: 0.247, blue: 0.369) // #F43F5E

    // Typography
    static let textPrimary   = Color.white
    static let textSecondary = Color(red: 0.576, green: 0.616, blue: 0.694) // #939DB1
    static let textMuted     = Color(red: 0.365, green: 0.400, blue: 0.478) // #5D667A

    // Curated Multi-Stop Gradients
    static let oceanGradient = LinearGradient(
        colors: [cobalt, sky, aqua],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )

    static let emeraldGradient = LinearGradient(
        colors: [emerald, aqua],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )

    static let sunsetGradient = LinearGradient(
        colors: [coral, amber],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )

    static let brandGradient = oceanGradient

    static let borderGradient = LinearGradient(
        colors: [hairlineTop, hairlineBot],
        startPoint: .top,
        endPoint: .bottom
    )
}

// MARK: - Clean Solid Backdrop (Zero Glitchy Blobs or Seams)

struct ProspectraBackdrop: View {
    var body: some View {
        ProspectraPalette.canvas
            .ignoresSafeArea()
    }
}

// MARK: - Real iOS 26 Liquid Glass Modifiers (Pure Clear Refractive Glass)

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
    var radius: CGFloat = 24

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

// MARK: - Elevated Card Modifier with Subtle Optional Corner Gradient Tint

struct DesignerCardModifier: ViewModifier {
    var radius: CGFloat = 22
    var padding: CGFloat = 18
    var accent: Color? = nil

    func body(content: Content) -> some View {
        content
            .padding(padding)
            .background(
                ZStack {
                    RoundedRectangle(cornerRadius: radius, style: .continuous)
                        .fill(ProspectraPalette.surface)

                    if let accent {
                        RoundedRectangle(cornerRadius: radius, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [accent.opacity(0.13), accent.opacity(0.02), .clear],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                    }

                    RoundedRectangle(cornerRadius: radius, style: .continuous)
                        .strokeBorder(
                            accent != nil
                                ? LinearGradient(
                                    colors: [accent!.opacity(0.32), Color.white.opacity(0.04)],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                  )
                                : ProspectraPalette.borderGradient,
                            lineWidth: 0.9
                        )
                }
                .shadow(color: Color.black.opacity(0.28), radius: 14, x: 0, y: 7)
            )
    }
}

// MARK: - Creative Scroll-Driven Card Choreography (Apple Music / Fitness+ Bloom)

struct CreativeScrollMotionModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .scrollTransition(.animated(.spring(response: 0.42, dampingFraction: 0.82))) { view, phase in
                view
                    .opacity(phase.isIdentity ? 1.0 : 0.72)
                    .scaleEffect(phase.isIdentity ? 1.0 : 0.95)
                    .offset(y: phase.isIdentity ? 0 : (phase.value > 0 ? 12 : -8))
            }
    }
}

extension View {
    func designerCard(radius: CGFloat = 22, padding: CGFloat = 18, accent: Color? = nil) -> some View {
        modifier(DesignerCardModifier(radius: radius, padding: padding, accent: accent))
    }

    func liquidGlassCapsule(interactive: Bool = true) -> some View {
        modifier(LiquidGlassCapsuleModifier(interactive: interactive))
    }

    func liquidGlassCard(radius: CGFloat = 24) -> some View {
        modifier(LiquidGlassCardModifier(radius: radius))
    }

    func creativeScrollMotion() -> some View {
        modifier(CreativeScrollMotionModifier())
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
            .offset(y: shown ? 0 : 20)
            .scaleEffect(shown ? 1 : 0.95)
            .onAppear {
                guard !shown else { return }
                let delay = min(Double(index) * 0.055, 0.30)
                withAnimation(.spring(response: 0.52, dampingFraction: 0.76).delay(delay)) {
                    shown = true
                }
            }
    }
}

// MARK: - Animated Counting Number View (Smooth Roll-Up from 0 on Appear)

struct AnimatedCountText: View {
    let value: Int
    var font: Font = .system(size: 28, weight: .bold, design: .rounded)
    var color: Color = .white
    @State private var displayed: Int = 0
    @State private var appeared = false

    var body: some View {
        Text("\(displayed)")
            .font(font)
            .foregroundStyle(color)
            .contentTransition(.numericText(value: Double(displayed)))
            .onAppear {
                guard !appeared else {
                    displayed = value
                    return
                }
                appeared = true
                withAnimation(.spring(response: 0.68, dampingFraction: 0.82).delay(0.08)) {
                    displayed = value
                }
            }
            .onChange(of: value) { _, newVal in
                withAnimation(.spring(response: 0.48, dampingFraction: 0.82)) {
                    displayed = newVal
                }
            }
    }
}

// MARK: - Bouncy Tactile Button Style with 3D Spring Feel

struct TactileButtonStyle: ButtonStyle {
    var scale: CGFloat = 0.95
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? scale : 1.0)
            .brightness(configuration.isPressed ? 0.04 : 0)
            .animation(.spring(response: 0.24, dampingFraction: 0.62), value: configuration.isPressed)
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
                .stroke(color.opacity(pulsing ? 0 : 0.6), lineWidth: 1.3)
                .frame(width: size, height: size)
                .scaleEffect(pulsing ? 2.3 : 1.0)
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

// MARK: - Sculpted Ocean-Gradient Brand Emblem

struct BrandLogoView: View {
    var size: CGFloat = 44
    var animated: Bool = false
    @State private var floatUp = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(ProspectraPalette.oceanGradient)
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                        .strokeBorder(Color.white.opacity(0.28), lineWidth: 1)
                )
                .shadow(color: ProspectraPalette.sky.opacity(0.32), radius: 12, x: 0, y: 5)

            Image(systemName: "paperplane.fill")
                .font(.system(size: size * 0.42, weight: .bold))
                .foregroundStyle(.white)
                .rotationEffect(.degrees(floatUp ? -4 : -10))
        }
        .frame(width: size, height: size)
        .offset(y: (animated && floatUp) ? -4 : 0)
        .onAppear {
            guard animated else { return }
            withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) {
                floatUp = true
            }
        }
    }
}

// MARK: - Curated Jewel-Gradient Business Avatar

struct BrandAvatarView: View {
    let name: String
    var size: CGFloat = 42

    private static let gradients: [[Color]] = [
        [Color(red: 0.15, green: 0.52, blue: 0.96), Color(red: 0.06, green: 0.72, blue: 0.78)], // Ocean -> Aqua
        [Color(red: 0.06, green: 0.74, blue: 0.52), Color(red: 0.04, green: 0.48, blue: 0.46)], // Emerald -> Teal
        [Color(red: 0.95, green: 0.32, blue: 0.42), Color(red: 0.96, green: 0.58, blue: 0.16)], // Coral -> Sunset
        [Color(red: 0.94, green: 0.62, blue: 0.08), Color(red: 0.72, green: 0.38, blue: 0.08)], // Gold -> Amber
        [Color(red: 0.22, green: 0.38, blue: 0.68), Color(red: 0.12, green: 0.22, blue: 0.42)], // Sapphire -> Slate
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
                .overlay(Circle().strokeBorder(Color.white.opacity(0.22), lineWidth: 1))
            Text(initials.isEmpty ? "PR" : initials)
                .font(.system(size: size * 0.35, weight: .bold, design: .rounded))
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
            .foregroundStyle(filled ? Color.white : color)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(
                Capsule()
                    .fill(filled ? color : color.opacity(0.15))
                    .overlay(
                        Capsule()
                            .strokeBorder(color.opacity(filled ? 0 : 0.28), lineWidth: 0.8)
                    )
            )
    }
}

// MARK: - Pure iOS 26 Liquid Glass Floating Menu Dock (ZERO Color, Pure Clear Refractive Glass)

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
                    withAnimation(.spring(response: 0.36, dampingFraction: 0.70)) {
                        selectedTab = tab.index
                    }
                } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: tab.icon)
                                .font(.system(size: 16.5, weight: isSelected ? .semibold : .regular))
                                .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.52))
                                .symbolEffect(.bounce, value: isSelected)
                                .scaleEffect(isSelected ? 1.1 : 1.0)
                                .offset(y: isSelected ? -1 : 0)

                            if badge > 0 {
                                Circle()
                                    .fill(ProspectraPalette.coral)
                                    .frame(width: 6.5, height: 6.5)
                                    .offset(x: 5, y: -3)
                            }
                        }

                        Text(tab.title)
                            .font(.system(size: 9.5, weight: isSelected ? .semibold : .medium))
                            .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.46))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .background {
                        if isSelected {
                            Capsule()
                                .fill(Color.white.opacity(0.14))
                                .overlay(
                                    Capsule()
                                        .strokeBorder(Color.white.opacity(0.25), lineWidth: 0.8)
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
        .shadow(color: Color.black.opacity(0.48), radius: 22, x: 0, y: 10)
        .padding(.horizontal, 18)
        .padding(.bottom, 6)
    }
}

// MARK: - Animated Multi-Stop Gradient Ring Gauge

struct AnimatedRingGauge: View {
    let progress: Double
    var size: CGFloat = 56
    var lineWidth: CGFloat = 5.5
    var accent: Color = ProspectraPalette.aqua
    @State private var animatedProgress: Double = 0

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.12), lineWidth: lineWidth)
            Circle()
                .trim(from: 0, to: max(0.04, min(animatedProgress, 1.0)))
                .stroke(
                    LinearGradient(
                        colors: [ProspectraPalette.sky, accent, ProspectraPalette.emerald],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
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
            withAnimation(.spring(response: 0.88, dampingFraction: 0.78).delay(0.1)) {
                animatedProgress = progress
            }
        }
        .onChange(of: progress) { _, newValue in
            withAnimation(.spring(response: 0.68, dampingFraction: 0.8)) {
                animatedProgress = newValue
            }
        }
    }
}

// MARK: - Mini Animated Score Ring (for Lead Rows)

struct MiniScoreRing: View {
    let score: Int
    @State private var drawn = false

    private var gradientColors: [Color] {
        if score >= 75 { return [ProspectraPalette.coral, ProspectraPalette.amber] }
        if score >= 55 { return [ProspectraPalette.amber, ProspectraPalette.aqua] }
        return [ProspectraPalette.sky, ProspectraPalette.aqua]
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.10), lineWidth: 3)
            Circle()
                .trim(from: 0, to: drawn ? min(max(Double(score) / 100.0, 0.08), 1.0) : 0)
                .stroke(
                    LinearGradient(colors: gradientColors, startPoint: .topLeading, endPoint: .bottomTrailing),
                    style: StrokeStyle(lineWidth: 3, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
            Text("\(score)")
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .foregroundStyle(.white)
        }
        .frame(width: 35, height: 35)
        .onAppear {
            withAnimation(.spring(response: 0.7, dampingFraction: 0.8)) {
                drawn = true
            }
        }
    }
}

// MARK: - Celebration Particle Sparkle Burst

struct SparkleBurstOverlay: View {
    let trigger: Int
    @State private var animating = false

    private let colors: [Color] = [
        ProspectraPalette.sky,
        ProspectraPalette.aqua,
        ProspectraPalette.emerald,
        ProspectraPalette.amber,
        .white
    ]

    var body: some View {
        ZStack {
            ForEach(0..<16, id: \.self) { i in
                let angle = Double(i) * (360.0 / 16.0) * .pi / 180.0
                let radius: CGFloat = animating ? CGFloat(72 + (i % 3) * 26) : 4
                Circle()
                    .fill(colors[i % colors.count])
                    .frame(width: CGFloat(5 + (i % 3) * 2), height: CGFloat(5 + (i % 3) * 2))
                    .offset(x: cos(angle) * radius, y: sin(angle) * radius)
                    .scaleEffect(animating ? 0.1 : 1.15)
                    .opacity(animating ? 0 : 0.95)
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            animating = false
            withAnimation(.spring(response: 0.6, dampingFraction: 0.7)) {
                animating = true
            }
        }
        .opacity(trigger == 0 ? 0 : 1)
    }
}

// MARK: - Creative Launch Splash Reveal

struct ProspectraSplashOverlay: View {
    @Binding var isShowing: Bool
    @State private var logoReady = false
    @State private var ringWave = false

    var body: some View {
        ZStack {
            ProspectraPalette.canvas.ignoresSafeArea()

            Circle()
                .strokeBorder(ProspectraPalette.oceanGradient, lineWidth: 1.8)
                .frame(width: 96, height: 96)
                .scaleEffect(ringWave ? 2.8 : 0.7)
                .opacity(ringWave ? 0 : 0.75)

            VStack(spacing: 15) {
                BrandLogoView(size: 78)
                    .scaleEffect(logoReady ? 1.0 : 0.68)
                    .opacity(logoReady ? 1 : 0)

                VStack(spacing: 5) {
                    Text("PROSPECTRA")
                        .font(.system(size: 25, weight: .bold, design: .rounded))
                        .tracking(3.8)
                        .foregroundStyle(.white)
                    Text("BY MHIDE")
                        .font(.system(size: 10, weight: .bold, design: .rounded))
                        .tracking(3.0)
                        .foregroundStyle(ProspectraPalette.aqua)
                }
                .offset(y: logoReady ? 0 : 12)
                .opacity(logoReady ? 1 : 0)
            }
        }
        .onAppear {
            withAnimation(.spring(response: 0.52, dampingFraction: 0.74)) {
                logoReady = true
            }
            withAnimation(.easeOut(duration: 0.9).delay(0.08)) {
                ringWave = true
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.98) {
                withAnimation(.easeInOut(duration: 0.36)) {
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

// MARK: - Clean Helpers

struct OrbitalRadarRing: View {
    var size: CGFloat = 24
    var color: Color = ProspectraPalette.aqua
    var body: some View {
        ProgressView().scaleEffect(size / 26).tint(color)
    }
}

// MARK: - Haptics

enum Haptics {
    static func tap() {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
    }
    static func tick() {
        UISelectionFeedbackGenerator().selectionChanged()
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
