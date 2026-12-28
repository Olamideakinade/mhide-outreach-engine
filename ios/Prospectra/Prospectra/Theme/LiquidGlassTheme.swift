import SwiftUI
import UIKit

// MARK: - Pure Black Apple Monochrome + Native iOS 26 Liquid Glass System
// Zero splash loader, zero colored gradients — pure #000000 black, crisp white,
// real clear Liquid Glass, and rich 60fps Apple choreography.

enum ProspectraPalette {
    // Pure Black & Graphite Surfaces
    static let canvas       = Color.black                                  // #000000
    static let surface      = Color(red: 0.082, green: 0.082, blue: 0.090) // #151517
    static let surfaceHigh  = Color(red: 0.129, green: 0.129, blue: 0.141) // #212124
    static let hairlineTop  = Color.white.opacity(0.12)
    static let hairlineBot  = Color.white.opacity(0.03)

    // Monochrome Primary + Restrained Apple System Status Colors
    static let cobalt       = Color.white
    static let sky          = Color.white
    static let aqua         = Color(white: 0.82)
    static let ice          = Color(white: 0.78)
    static let emerald      = Color(red: 0.188, green: 0.820, blue: 0.345) // Apple System Green
    static let amber        = Color(red: 1.000, green: 0.624, blue: 0.039) // Apple System Orange
    static let coral        = Color(red: 1.000, green: 0.271, blue: 0.227) // Apple System Red

    // Typography
    static let textPrimary   = Color.white
    static let textSecondary = Color(red: 0.557, green: 0.557, blue: 0.576) // #8E8E93
    static let textMuted     = Color(red: 0.388, green: 0.388, blue: 0.400) // #636366

    // Monochrome Gradients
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

// MARK: - Pure Solid Black Backdrop

struct ProspectraBackdrop: View {
    var body: some View {
        Color.black.ignoresSafeArea()
    }
}

// MARK: - Native iOS 26 Liquid Glass Modifiers (Pure Clear Glass)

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

// MARK: - Pure Monochrome Elevated Card Modifier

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

// MARK: - Creative 3D Scroll-Driven Choreography (Cards Bloom & Tilt Smoothly on Scroll)

struct CreativeScrollMotionModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .scrollTransition(.animated(.spring(response: 0.42, dampingFraction: 0.80))) { view, phase in
                view
                    .opacity(phase.isIdentity ? 1.0 : 0.65)
                    .scaleEffect(phase.isIdentity ? 1.0 : 0.94)
                    .offset(y: phase.isIdentity ? 0 : (phase.value > 0 ? 16 : -10))
                    .rotation3DEffect(
                        .degrees(phase.isIdentity ? 0 : Double(phase.value) * 4.5),
                        axis: (x: 1, y: 0, z: 0)
                    )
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

// MARK: - Fluid Spring Card Entrance (Cascade Scale + Blur-Free Lift)

struct StaggerEntranceModifier: ViewModifier {
    let index: Int
    @State private var shown = false

    func body(content: Content) -> some View {
        content
            .opacity(shown ? 1 : 0)
            .offset(y: shown ? 0 : 22)
            .scaleEffect(shown ? 1 : 0.94)
            .onAppear {
                guard !shown else { return }
                let delay = min(Double(index) * 0.055, 0.30)
                withAnimation(.spring(response: 0.50, dampingFraction: 0.75).delay(delay)) {
                    shown = true
                }
            }
    }
}

// MARK: - Smooth Counting Number Roll-Up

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
                withAnimation(.spring(response: 0.65, dampingFraction: 0.80).delay(0.06)) {
                    displayed = value
                }
            }
            .onChange(of: value) { _, newVal in
                withAnimation(.spring(response: 0.45, dampingFraction: 0.80)) {
                    displayed = newVal
                }
            }
    }
}

// MARK: - Bouncy Spring Press Button Style

struct TactileButtonStyle: ButtonStyle {
    var scale: CGFloat = 0.94
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? scale : 1.0)
            .opacity(configuration.isPressed ? 0.86 : 1.0)
            .animation(.spring(response: 0.22, dampingFraction: 0.60), value: configuration.isPressed)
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

// MARK: - Pure Monochrome Brand Emblem

struct BrandLogoView: View {
    var size: CGFloat = 44
    var animated: Bool = false
    @State private var floatUp = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(ProspectraPalette.surfaceHigh)
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                        .strokeBorder(Color.white.opacity(0.18), lineWidth: 1)
                )
            Image(systemName: "paperplane.fill")
                .font(.system(size: size * 0.42, weight: .semibold))
                .foregroundStyle(.white)
                .rotationEffect(.degrees(floatUp ? -4 : -9))
        }
        .frame(width: size, height: size)
        .offset(y: (animated && floatUp) ? -3.5 : 0)
        .onAppear {
            guard animated else { return }
            withAnimation(.easeInOut(duration: 2.3).repeatForever(autoreverses: true)) {
                floatUp = true
            }
        }
    }
}

// MARK: - Clean Dark Monochrome Business Avatar

struct BrandAvatarView: View {
    let name: String
    var size: CGFloat = 42

    private static let tones: [[Color]] = [
        [Color(white: 0.23), Color(white: 0.13)],
        [Color(white: 0.19), Color(white: 0.11)],
        [Color(white: 0.26), Color(white: 0.15)],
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
                .overlay(Circle().strokeBorder(Color.white.opacity(0.15), lineWidth: 0.9))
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

// MARK: - Pure iOS 26 Liquid Glass Floating Dock (Zero Color, Interactive Spring Bounce)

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
                    withAnimation(.spring(response: 0.34, dampingFraction: 0.68)) {
                        selectedTab = tab.index
                    }
                } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: tab.icon)
                                .font(.system(size: 16.5, weight: isSelected ? .semibold : .regular))
                                .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.48))
                                .symbolEffect(.bounce, value: isSelected)
                                .scaleEffect(isSelected ? 1.12 : 1.0)
                                .offset(y: isSelected ? -1.5 : 0)

                            if badge > 0 {
                                Circle()
                                    .fill(ProspectraPalette.coral)
                                    .frame(width: 6.5, height: 6.5)
                                    .offset(x: 5, y: -3)
                            }
                        }

                        Text(tab.title)
                            .font(.system(size: 9.5, weight: isSelected ? .semibold : .medium))
                            .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.44))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 9)
                    .contentShape(Rectangle())
                    .background {
                        if isSelected {
                            Capsule()
                                .fill(Color.white.opacity(0.15))
                                .overlay(
                                    Capsule()
                                        .strokeBorder(Color.white.opacity(0.26), lineWidth: 0.8)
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
        .liquidGlassCapsule(interactive: false)
        .shadow(color: Color.black.opacity(0.5), radius: 20, x: 0, y: 10)
        .padding(.horizontal, 18)
        .padding(.bottom, 6)
    }
}

// MARK: - Emerald Green Circular Quota Ring Gauge with Breathing Halo & Tip Orb

struct AnimatedRingGauge: View {
    let progress: Double
    var size: CGFloat = 58
    var lineWidth: CGFloat = 5.5
    var accent: Color = ProspectraPalette.emerald
    @State private var animatedProgress: Double = 0
    @State private var glowPulse = false

    var body: some View {
        let clamped = max(0.03, min(animatedProgress, 1.0))
        let tipAngle = (clamped * 360.0 - 90.0) * .pi / 180.0
        let radius = size / 2.0

        ZStack {
            // Subtle breathing emerald ambient halo
            Circle()
                .stroke(accent.opacity(glowPulse ? 0.24 : 0.08), lineWidth: lineWidth + 4)
                .scaleEffect(glowPulse ? 1.05 : 0.98)

            // Track
            Circle()
                .stroke(Color.white.opacity(0.11), lineWidth: lineWidth)

            // Active Emerald Arc
            Circle()
                .trim(from: 0, to: clamped)
                .stroke(
                    LinearGradient(
                        colors: [accent.opacity(0.75), accent],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    style: StrokeStyle(lineWidth: lineWidth, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
                .shadow(color: accent.opacity(0.45), radius: 6, x: 0, y: 0)

            // Glowing Leading Tip Dot
            Circle()
                .fill(Color.white)
                .frame(width: lineWidth + 1.5, height: lineWidth + 1.5)
                .shadow(color: accent, radius: 5)
                .offset(
                    x: cos(tipAngle) * radius,
                    y: sin(tipAngle) * radius
                )
                .opacity(progress > 0 ? 1 : 0)

            Text("\(Int(round(min(progress, 1.0) * 100)))%")
                .font(.system(size: size * 0.235, weight: .bold, design: .rounded))
                .foregroundStyle(accent)
                .contentTransition(.numericText())
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.spring(response: 0.92, dampingFraction: 0.76).delay(0.08)) {
                animatedProgress = progress
            }
            withAnimation(.easeInOut(duration: 1.9).repeatForever(autoreverses: true)) {
                glowPulse = true
            }
        }
        .onChange(of: progress) { _, newValue in
            withAnimation(.spring(response: 0.65, dampingFraction: 0.78)) {
                animatedProgress = newValue
            }
        }
    }
}

// MARK: - Animated Checkmark Circle for Multi-Select Delete & Suppress

struct AnimatedCheckCircle: View {
    let checked: Bool

    var body: some View {
        ZStack {
            Circle()
                .fill(checked ? ProspectraPalette.emerald : Color.white.opacity(0.06))
                .frame(width: 24, height: 24)
                .overlay(
                    Circle()
                        .strokeBorder(checked ? ProspectraPalette.emerald : Color.white.opacity(0.28), lineWidth: 1.4)
                )
            if checked {
                Image(systemName: "checkmark")
                    .font(.system(size: 11.5, weight: .black))
                    .foregroundStyle(Color.black)
                    .transition(.scale.combined(with: .opacity))
            }
        }
        .scaleEffect(checked ? 1.06 : 1.0)
        .animation(.spring(response: 0.26, dampingFraction: 0.65), value: checked)
    }
}

// MARK: - Floating Liquid Glass Bulk Action Bar (Delete / Suppress / Approve Checked Items)

struct FloatingBulkActionBar: View {
    let count: Int
    var showApprove: Bool = false
    var onApprove: (() -> Void)? = nil
    let onSuppress: () -> Void
    let onDelete: () -> Void
    let onCancel: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Button(action: onCancel) {
                HStack(spacing: 5) {
                    Image(systemName: "xmark")
                        .font(.system(size: 11, weight: .bold))
                    Text("\(count)")
                        .font(.system(size: 13, weight: .bold, design: .rounded))
                        .contentTransition(.numericText())
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 11)
                .padding(.vertical, 8)
                .background(Capsule().fill(Color.white.opacity(0.12)))
            }
            .buttonStyle(TactileButtonStyle())

            Spacer(minLength: 4)

            if showApprove, let onApprove {
                Button(action: onApprove) {
                    Label("Approve", systemImage: "checkmark")
                        .font(.system(size: 12.5, weight: .bold, design: .rounded))
                        .foregroundStyle(Color.black)
                        .padding(.horizontal, 13)
                        .padding(.vertical, 8.5)
                        .background(Capsule().fill(ProspectraPalette.emerald))
                }
                .buttonStyle(TactileButtonStyle())
            }

            Button(action: onSuppress) {
                Label("Suppress", systemImage: "hand.raised.slash.fill")
                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                    .foregroundStyle(ProspectraPalette.amber)
                    .padding(.horizontal, 13)
                    .padding(.vertical, 8.5)
                    .background(
                        Capsule()
                            .fill(ProspectraPalette.amber.opacity(0.16))
                            .overlay(Capsule().strokeBorder(ProspectraPalette.amber.opacity(0.4), lineWidth: 0.9))
                    )
            }
            .buttonStyle(TactileButtonStyle())

            Button(action: onDelete) {
                Label("Delete", systemImage: "trash.fill")
                    .font(.system(size: 12.5, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 13)
                    .padding(.vertical, 8.5)
                    .background(Capsule().fill(ProspectraPalette.coral))
            }
            .buttonStyle(TactileButtonStyle())
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .liquidGlassCapsule(interactive: false)
        .shadow(color: Color.black.opacity(0.6), radius: 22, x: 0, y: 10)
        .padding(.horizontal, 18)
    }
}

// MARK: - Mini Animated Score Ring

struct MiniScoreRing: View {
    let score: Int
    @State private var drawn = false

    private var color: Color {
        if score >= 75 { return ProspectraPalette.emerald }
        if score >= 55 { return ProspectraPalette.amber }
        return Color.white.opacity(0.65)
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.10), lineWidth: 2.8)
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
            withAnimation(.spring(response: 0.65, dampingFraction: 0.80)) {
                drawn = true
            }
        }
    }
}

// MARK: - Crisp Monochrome Sparkle Burst

struct SparkleBurstOverlay: View {
    let trigger: Int
    @State private var animating = false

    var body: some View {
        ZStack {
            ForEach(0..<14, id: \.self) { i in
                let angle = Double(i) * (360.0 / 14.0) * .pi / 180.0
                let radius: CGFloat = animating ? CGFloat(68 + (i % 3) * 24) : 4
                Circle()
                    .fill(i % 3 == 0 ? ProspectraPalette.emerald : Color.white)
                    .frame(width: CGFloat(4 + (i % 2) * 2), height: CGFloat(4 + (i % 2) * 2))
                    .offset(x: cos(angle) * radius, y: sin(angle) * radius)
                    .scaleEffect(animating ? 0.1 : 1.1)
                    .opacity(animating ? 0 : 0.9)
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            animating = false
            withAnimation(.spring(response: 0.56, dampingFraction: 0.72)) {
                animating = true
            }
        }
        .opacity(trigger == 0 ? 0 : 1)
    }
}

// MARK: - Luxury Monochrome Orbital Liquid-Glass Preloader (Replaces Ugly Grey Boxes)

struct LuxuryPreloaderView: View {
    var subtitle: String = "SYNCING CLOUD ENGINE"
    @State private var spinOuter = false
    @State private var spinInner = false
    @State private var breathe = false
    @State private var sweep: CGFloat = -0.7
    @State private var stepIndex = 0

    private let phases = [
        "SYNCING CLOUD ENGINE",
        "STREAMING LIVE PIPELINE",
        "VERIFYING TELEMETRY"
    ]

    private let phaseTimer = Timer.publish(every: 1.6, on: .main, in: .common).autoconnect()

    var body: some View {
        VStack(spacing: 24) {
            ZStack {
                // Soft ambient monochrome halo ring
                Circle()
                    .stroke(Color.white.opacity(breathe ? 0.05 : 0.14), lineWidth: 1)
                    .frame(width: 112, height: 112)
                    .scaleEffect(breathe ? 1.16 : 0.94)

                // Outer precision silver arc
                Circle()
                    .trim(from: 0.0, to: 0.62)
                    .stroke(
                        AngularGradient(
                            colors: [.clear, Color.white.opacity(0.25), Color.white],
                            center: .center
                        ),
                        style: StrokeStyle(lineWidth: 2.2, lineCap: .round)
                    )
                    .frame(width: 88, height: 88)
                    .rotationEffect(.degrees(spinOuter ? 360 : 0))

                // Counter-rotating inner precision arc
                Circle()
                    .trim(from: 0.08, to: 0.48)
                    .stroke(
                        AngularGradient(
                            colors: [.clear, Color.white.opacity(0.75)],
                            center: .center
                        ),
                        style: StrokeStyle(lineWidth: 1.6, lineCap: .round)
                    )
                    .frame(width: 68, height: 68)
                    .rotationEffect(.degrees(spinInner ? -360 : 0))

                // Liquid Glass center orb + breathing paperplane
                ZStack {
                    if #available(iOS 26.0, *) {
                        Circle()
                            .fill(Color.white.opacity(0.04))
                            .frame(width: 48, height: 48)
                            .glassEffect(.regular, in: Circle())
                    } else {
                        Circle()
                            .fill(.ultraThinMaterial)
                            .frame(width: 48, height: 48)
                            .overlay(Circle().strokeBorder(Color.white.opacity(0.2), lineWidth: 0.8))
                    }

                    Image(systemName: "paperplane.fill")
                        .font(.system(size: 18, weight: .semibold))
                        .foregroundStyle(.white)
                        .rotationEffect(.degrees(breathe ? -4 : -12))
                        .scaleEffect(breathe ? 1.08 : 0.94)
                }
            }

            VStack(spacing: 10) {
                Text(phases[stepIndex % phases.count])
                    .font(.system(size: 10.5, weight: .bold, design: .rounded))
                    .tracking(2.2)
                    .foregroundStyle(Color.white.opacity(0.82))
                    .contentTransition(.numericText())

                // Ultra-slim monochrome silver laser sweep bar
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(Color.white.opacity(0.08))
                        Capsule()
                            .fill(
                                LinearGradient(
                                    colors: [.clear, .white, .clear],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                )
                            )
                            .frame(width: geo.size.width * 0.45)
                            .offset(x: sweep * geo.size.width)
                    }
                }
                .frame(width: 140, height: 2.5)
                .clipShape(Capsule())
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 48)
        .onAppear {
            withAnimation(.linear(duration: 1.55).repeatForever(autoreverses: false)) {
                spinOuter = true
            }
            withAnimation(.linear(duration: 2.2).repeatForever(autoreverses: false)) {
                spinInner = true
            }
            withAnimation(.easeInOut(duration: 1.4).repeatForever(autoreverses: true)) {
                breathe = true
            }
            withAnimation(.easeInOut(duration: 1.15).repeatForever(autoreverses: true)) {
                sweep = 0.85
            }
        }
        .onReceive(phaseTimer) { _ in
            withAnimation(.easeInOut(duration: 0.35)) {
                stepIndex += 1
            }
        }
    }
}

struct ShimmerCard: View {
    var height: CGFloat = 104

    var body: some View {
        LuxuryPreloaderView()
    }
}

struct OrbitalRadarRing: View {
    var size: CGFloat = 24
    var color: Color = .white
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
