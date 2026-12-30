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

    // Monochrome Primary + Refined Modern Green & Apple System Status Colors
    static let cobalt          = Color.white
    static let sky             = Color.white
    static let aqua            = Color(white: 0.82)
    static let ice             = Color(white: 0.78)
    static let emerald         = Color(red: 0.133, green: 0.773, blue: 0.369) // Modern Emerald Green (#22C55E)
    static let modernGreen     = Color(red: 0.133, green: 0.773, blue: 0.369) // #22C55E
    static let modernGreenDeep = Color(red: 0.063, green: 0.725, blue: 0.506) // #10B981
    static let modernGreenMint = Color(red: 0.204, green: 0.827, blue: 0.600) // #34D399
    static let amber           = Color(red: 1.000, green: 0.624, blue: 0.039) // Apple System Orange
    static let coral           = Color(red: 1.000, green: 0.271, blue: 0.227) // Apple System Red

    static let modernGreenGradient = LinearGradient(
        colors: [modernGreenMint, modernGreen, modernGreenDeep],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )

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

// MARK: - Pure Monochrome Elevated Card Modifier (With Subtle Titanium Rim Breath)

struct DesignerCardModifier: ViewModifier {
    var radius: CGFloat = 22
    var padding: CGFloat = 18
    var accent: Color? = nil

    func body(content: Content) -> some View {
        // Static refined titanium rim: identical visual look without spawning 80+ infinite
        // repeatForever border animations inside scrolling lists (major 120Hz scroll win).
        content
            .padding(padding)
            .background(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .fill(ProspectraPalette.surface)
                    .overlay(
                        RoundedRectangle(cornerRadius: radius, style: .continuous)
                            .strokeBorder(
                                LinearGradient(
                                    colors: [
                                        (accent ?? Color.white).opacity(0.14),
                                        Color.white.opacity(0.03)
                                    ],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                ),
                                lineWidth: 0.95
                            )
                    )
            )
    }
}

// MARK: - Creative 120Hz GPU Scroll-Driven Choreography (Zero Blur Lag — Pure RenderServer Transforms)

struct CreativeScrollMotionModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .scrollTransition(.interactive(timingCurve: .easeOut)) { view, phase in
                view
                    .opacity(phase.isIdentity ? 1.0 : 0.76)
                    .scaleEffect(phase.isIdentity ? 1.0 : 0.955)
                    .offset(y: phase.isIdentity ? 0 : (phase.value > 0 ? 14 : -8))
                    .rotation3DEffect(
                        .degrees(phase.isIdentity ? 0 : Double(phase.value) * 4.0),
                        axis: (x: 1, y: 0, z: 0),
                        perspective: 0.7
                    )
            }
    }
}

// MARK: - Native-Smooth Swipe-to-Delete / Suppress Wrapper for ScrollView Cards

struct SwipeActionsRow<Content: View>: View {
    let onDelete: () -> Void
    var onSuppress: (() -> Void)? = nil
    @ViewBuilder let content: () -> Content

    @State private var offsetX: CGFloat = 0
    @State private var isOpen = false

    private var actionWidth: CGFloat { onSuppress == nil ? 76 : 148 }

    var body: some View {
        ZStack(alignment: .trailing) {
            HStack(spacing: 8) {
                if let onSuppress {
                    Button {
                        close()
                        onSuppress()
                    } label: {
                        VStack(spacing: 4) {
                            Image(systemName: "hand.raised.slash.fill")
                                .font(.system(size: 16, weight: .bold))
                            Text("Block")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                        }
                        .foregroundStyle(ProspectraPalette.amber)
                        .frame(width: 64)
                        .frame(maxHeight: .infinity)
                        .background(
                            RoundedRectangle(cornerRadius: 18, style: .continuous)
                                .fill(ProspectraPalette.amber.opacity(0.18))
                        )
                    }
                    .buttonStyle(.plain)
                }

                Button {
                    close()
                    onDelete()
                } label: {
                    VStack(spacing: 4) {
                        Image(systemName: "trash.fill")
                            .font(.system(size: 16, weight: .bold))
                        Text("Delete")
                            .font(.system(size: 10, weight: .bold, design: .rounded))
                    }
                    .foregroundStyle(ProspectraPalette.coral)
                    .frame(width: 64)
                    .frame(maxHeight: .infinity)
                    .background(
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(ProspectraPalette.coral.opacity(0.20))
                    )
                }
                .buttonStyle(.plain)
            }
            .padding(.trailing, 2)
            .opacity(offsetX < -8 ? 1 : 0)

            content()
                .offset(x: offsetX)
                .simultaneousGesture(
                    DragGesture(minimumDistance: 22, coordinateSpace: .local)
                        .onChanged { value in
                            let dx = value.translation.width
                            let dy = abs(value.translation.height)
                            guard abs(dx) > dy * 1.4 else { return }
                            let base: CGFloat = isOpen ? -actionWidth : 0
                            let proposed = base + dx
                            offsetX = min(0, max(-actionWidth - 28, proposed))
                        }
                        .onEnded { value in
                            let dx = value.translation.width
                            let dy = abs(value.translation.height)
                            guard abs(dx) > dy * 1.2 else {
                                if isOpen && dx > 12 { close() }
                                return
                            }
                            withAnimation(.spring(response: 0.30, dampingFraction: 0.80)) {
                                if offsetX < -actionWidth * 0.45 {
                                    offsetX = -actionWidth
                                    isOpen = true
                                } else {
                                    offsetX = 0
                                    isOpen = false
                                }
                            }
                        }
                )
        }
        .clipped()
    }

    private func close() {
        withAnimation(.spring(response: 0.25, dampingFraction: 0.85)) {
            offsetX = 0
            isOpen = false
        }
    }
}

// MARK: - Clean Monochrome Silver Light Sheen Across Cards (Zero Color Tint, Zero CPU)

struct CardSpecularSweepModifier: ViewModifier {
    var radius: CGFloat = 22
    var delay: Double = 0.0
    @State private var sweep: CGFloat = -1.35

    func body(content: Content) -> some View {
        content
            .overlay {
                GeometryReader { geo in
                    LinearGradient(
                        colors: [
                            .clear,
                            Color.white.opacity(0.025),
                            Color.white.opacity(0.075),
                            Color.white.opacity(0.02),
                            .clear,
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                    .frame(width: max(84, geo.size.width * 0.46))
                    .offset(x: sweep * geo.size.width)
                }
                .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
                .allowsHitTesting(false)
            }
            .onAppear {
                withAnimation(.easeInOut(duration: 4.4).delay(delay).repeatForever(autoreverses: false)) {
                    sweep = 1.65
                }
            }
    }
}

// MARK: - Luxury Monochrome Silver Light Glint for Primary White Capsule Buttons

struct MetallicShimmerModifier: ViewModifier {
    @State private var phase: CGFloat = -1.15

    func body(content: Content) -> some View {
        content
            .overlay {
                GeometryReader { geo in
                    LinearGradient(
                        colors: [
                            .clear,
                            Color.black.opacity(0.08),
                            Color.white.opacity(0.85),
                            Color.black.opacity(0.05),
                            .clear
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                    .frame(width: max(48, geo.size.width * 0.40))
                    .offset(x: phase * geo.size.width)
                    .blendMode(.softLight)
                }
                .clipShape(Capsule())
                .allowsHitTesting(false)
            }
            .onAppear {
                withAnimation(.easeInOut(duration: 2.35).delay(0.35).repeatForever(autoreverses: false)) {
                    phase = 1.5
                }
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

    func metallicShimmer() -> some View {
        modifier(MetallicShimmerModifier())
    }

    func cardLightSweep(radius: CGFloat = 22, delay: Double = 0.0) -> some View {
        modifier(CardSpecularSweepModifier(radius: radius, delay: delay))
    }
}

// MARK: - Fluid 120Hz 3D Spring Card Entrance (Zero Blur Pass — Instant Crisp ProMotion)

struct StaggerEntranceModifier: ViewModifier {
    let index: Int
    @State private var shown = false

    func body(content: Content) -> some View {
        content
            .opacity(shown ? 1 : 0)
            .offset(y: shown ? 0 : 22)
            .scaleEffect(shown ? 1 : 0.945)
            .rotation3DEffect(
                .degrees(shown ? 0 : 4.5),
                axis: (x: 1, y: 0, z: 0),
                perspective: 0.7
            )
            .onAppear {
                guard !shown else { return }
                let delay = min(Double(index) * 0.045, 0.25)
                withAnimation(.spring(response: 0.46, dampingFraction: 0.76).delay(delay)) {
                    shown = true
                }
            }
    }
}

// MARK: - Smooth Counting Number Roll-Up + Kinetic Scale Pop

struct AnimatedCountText: View {
    let value: Int
    var font: Font = .system(size: 28, weight: .bold, design: .rounded)
    var color: Color = .white
    @State private var displayed: Int = 0
    @State private var appeared = false
    @State private var pop = false

    var body: some View {
        Text("\(displayed)")
            .font(font)
            .foregroundStyle(color)
            .contentTransition(.numericText(value: Double(displayed)))
            .scaleEffect(pop ? 1.07 : 1.0)
            .onAppear {
                guard !appeared else {
                    displayed = value
                    return
                }
                appeared = true
                withAnimation(.spring(response: 0.62, dampingFraction: 0.72).delay(0.05)) {
                    displayed = value
                }
            }
            .onChange(of: value) { _, newVal in
                pop = true
                withAnimation(.spring(response: 0.42, dampingFraction: 0.68)) {
                    displayed = newVal
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.22) {
                    withAnimation(.spring(response: 0.35, dampingFraction: 0.72)) {
                        pop = false
                    }
                }
            }
    }
}

// MARK: - Bouncy 3D Magnetic Spring Press Button Style

struct TactileButtonStyle: ButtonStyle {
    var scale: CGFloat = 0.925
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? scale : 1.0)
            .rotation3DEffect(
                .degrees(configuration.isPressed ? 3.2 : 0.0),
                axis: (x: 1, y: -0.25, z: 0),
                perspective: 0.65
            )
            .brightness(configuration.isPressed ? 0.05 : 0.0)
            .opacity(configuration.isPressed ? 0.90 : 1.0)
            .animation(.spring(response: 0.20, dampingFraction: 0.50), value: configuration.isPressed)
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

// MARK: - Pure Monochrome Brand Emblem (3D Banking Flight Hover)

struct BrandLogoView: View {
    var size: CGFloat = 44
    var animated: Bool = false
    @State private var floatUp = false
    @State private var bankRoll = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(ProspectraPalette.surfaceHigh)
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                        .strokeBorder(Color.white.opacity(floatUp ? 0.28 : 0.14), lineWidth: 1)
                )
            Image(systemName: "paperplane.fill")
                .font(.system(size: size * 0.42, weight: .semibold))
                .foregroundStyle(.white)
                .rotationEffect(.degrees(floatUp ? -3 : -11))
                .rotation3DEffect(
                    .degrees(bankRoll ? 14 : -10),
                    axis: (x: 0.4, y: 1.0, z: 0.2)
                )
                .scaleEffect(floatUp ? 1.06 : 0.96)
        }
        .frame(width: size, height: size)
        .offset(y: (animated && floatUp) ? -3.2 : 1.2)
        .onAppear {
            guard animated else { return }
            withAnimation(.easeInOut(duration: 2.1).repeatForever(autoreverses: true)) {
                floatUp = true
            }
            withAnimation(.easeInOut(duration: 2.9).repeatForever(autoreverses: true)) {
                bankRoll = true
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
                    withAnimation(.spring(response: 0.30, dampingFraction: 0.56)) {
                        selectedTab = tab.index
                    }
                } label: {
                    VStack(spacing: 3) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: tab.icon)
                                .font(.system(size: 16.5, weight: isSelected ? .semibold : .regular))
                                .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.48))
                                .symbolEffect(.bounce.up.byLayer, value: isSelected)
                                .scaleEffect(isSelected ? 1.15 : 1.0)
                                .offset(y: isSelected ? -2.0 : 0)

                            if badge > 0 {
                                Circle()
                                    .fill(ProspectraPalette.coral)
                                    .frame(width: 7, height: 7)
                                    .shadow(color: ProspectraPalette.coral.opacity(0.65), radius: 3)
                                    .offset(x: 5, y: -3)
                                    .transition(.scale.combined(with: .opacity))
                            }
                        }

                        Text(tab.title)
                            .font(.system(size: 10, weight: isSelected ? .semibold : .medium, design: .rounded))
                            .foregroundStyle(isSelected ? Color.white : Color.white.opacity(0.60))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8.5)
                    .contentShape(Rectangle())
                    .background {
                        if isSelected {
                            Capsule()
                                .fill(
                                    LinearGradient(
                                        colors: [Color.white.opacity(0.22), Color.white.opacity(0.11)],
                                        startPoint: .top,
                                        endPoint: .bottom
                                    )
                                )
                                .overlay(
                                    Capsule()
                                        .strokeBorder(
                                            LinearGradient(
                                                colors: [Color.white.opacity(0.42), Color.white.opacity(0.14)],
                                                startPoint: .top,
                                                endPoint: .bottom
                                            ),
                                            lineWidth: 0.9
                                        )
                                )
                                .shadow(color: Color.white.opacity(0.14), radius: 8, x: 0, y: 2)
                                .matchedGeometryEffect(id: "dock_glass_pill", in: dockNS)
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 6)
        .padding(.vertical, 5)
        .liquidGlassCapsule(interactive: false)
        .shadow(color: Color.black.opacity(0.55), radius: 22, x: 0, y: 10)
        .padding(.horizontal, 16)
        .padding(.bottom, 6)
    }
}

// MARK: - Modern Emerald Green Circular Quota Ring Gauge with Dual Orbit & Tip Orb

struct AnimatedRingGauge: View {
    let progress: Double
    var size: CGFloat = 58
    var lineWidth: CGFloat = 5.5
    var accent: Color = ProspectraPalette.modernGreen
    @State private var animatedProgress: Double = 0
    @State private var glowPulse = false
    @State private var orbitSpin = false

    var body: some View {
        let clamped = max(0.03, min(animatedProgress, 1.0))
        let tipAngle = (clamped * 360.0 - 90.0) * .pi / 180.0
        let radius = size / 2.0
        let livePercent = Int(round(min(animatedProgress, 1.0) * 100))

        ZStack {
            // Subtle breathing modern green ambient halo
            Circle()
                .stroke(accent.opacity(glowPulse ? 0.30 : 0.08), lineWidth: lineWidth + 5.0)
                .scaleEffect(glowPulse ? 1.10 : 0.95)

            // Counter-rotating micro-satellite outer precision arc
            Circle()
                .trim(from: 0.0, to: 0.22)
                .stroke(
                    AngularGradient(
                        colors: [.clear, accent.opacity(0.45), Color.white.opacity(0.75)],
                        center: .center
                    ),
                    style: StrokeStyle(lineWidth: 1.2, lineCap: .round)
                )
                .frame(width: size + 9, height: size + 9)
                .rotationEffect(.degrees(orbitSpin ? 360 : 0))

            // Track
            Circle()
                .stroke(Color.white.opacity(0.11), lineWidth: lineWidth)

            // Active Modern Green Arc
            Circle()
                .trim(from: 0, to: clamped)
                .stroke(
                    LinearGradient(
                        colors: [ProspectraPalette.modernGreenDeep, accent, ProspectraPalette.modernGreenMint],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    style: StrokeStyle(lineWidth: lineWidth, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
                .shadow(color: accent.opacity(0.50), radius: 7.5, x: 0, y: 0)

            // Glowing Leading Tip Dot
            Circle()
                .fill(Color.white)
                .frame(width: lineWidth + 2.0, height: lineWidth + 2.0)
                .shadow(color: accent, radius: 6.0)
                .scaleEffect(glowPulse ? 1.15 : 0.92)
                .offset(
                    x: cos(tipAngle) * radius,
                    y: sin(tipAngle) * radius
                )
                .opacity(progress > 0 ? 1 : 0)

            Text("\(livePercent)%")
                .font(.system(size: size * 0.235, weight: .bold, design: .rounded))
                .foregroundStyle(accent)
                .contentTransition(.numericText(value: Double(livePercent)))
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.spring(response: 0.90, dampingFraction: 0.68).delay(0.08)) {
                animatedProgress = progress
            }
            withAnimation(.easeInOut(duration: 1.75).repeatForever(autoreverses: true)) {
                glowPulse = true
            }
            withAnimation(.linear(duration: 5.2).repeatForever(autoreverses: false)) {
                orbitSpin = true
            }
        }
        .onChange(of: progress) { _, newValue in
            withAnimation(.spring(response: 0.62, dampingFraction: 0.70)) {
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

// MARK: - Supernova Shockwave + Multi-Ring Emerald/Silver Starburst

struct SparkleBurstOverlay: View {
    let trigger: Int
    @State private var animating = false

    var body: some View {
        ZStack {
            // Expanding shockwave halo ring
            Circle()
                .stroke(
                    LinearGradient(
                        colors: [ProspectraPalette.modernGreen, Color.white.opacity(0.6)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: animating ? 0.6 : 3.2
                )
                .frame(width: animating ? 210 : 16, height: animating ? 210 : 16)
                .opacity(animating ? 0 : 0.75)

            ForEach(0..<20, id: \.self) { i in
                let angle = Double(i) * (360.0 / 20.0) * .pi / 180.0
                let radius: CGFloat = animating ? CGFloat(74 + (i % 4) * 26) : 4
                Circle()
                    .fill(i % 2 == 0 ? ProspectraPalette.modernGreen : Color.white)
                    .frame(width: CGFloat(3.5 + Double(i % 3) * 1.8), height: CGFloat(3.5 + Double(i % 3) * 1.8))
                    .shadow(color: ProspectraPalette.modernGreen.opacity(0.7), radius: 5)
                    .offset(x: cos(angle) * radius, y: sin(angle) * radius)
                    .scaleEffect(animating ? 0.08 : 1.15)
                    .opacity(animating ? 0 : 0.95)
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            animating = false
            withAnimation(.spring(response: 0.62, dampingFraction: 0.70)) {
                animating = true
            }
        }
        .opacity(trigger == 0 ? 0 : 1)
    }
}

// MARK: - Live 360° Tactical Sonic Radar Scanner with Glowing Target Blips

struct SonicRadarSweepView: View {
    var size: CGFloat = 40
    var color: Color = ProspectraPalette.modernGreen
    var fast: Bool = false
    @State private var angle: Double = 0
    @State private var blipPulse = false

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.30, style: .continuous)
                .fill(Color.white.opacity(0.06))
                .overlay(
                    RoundedRectangle(cornerRadius: size * 0.30, style: .continuous)
                        .strokeBorder(color.opacity(0.28), lineWidth: 0.85)
                )

            // Concentric radar rings
            Circle()
                .stroke(color.opacity(0.18), lineWidth: 0.8)
                .frame(width: size * 0.74, height: size * 0.74)
            Circle()
                .stroke(color.opacity(0.14), lineWidth: 0.7)
                .frame(width: size * 0.44, height: size * 0.44)

            // Rotating Conic Radar Beam
            Circle()
                .fill(
                    AngularGradient(
                        gradient: Gradient(colors: [
                            .clear,
                            .clear,
                            color.opacity(0.06),
                            color.opacity(0.42),
                        ]),
                        center: .center
                    )
                )
                .frame(width: size * 0.76, height: size * 0.76)
                .rotationEffect(.degrees(angle))

            // Glowing live target blips
            Circle()
                .fill(Color.white)
                .frame(width: 3.6, height: 3.6)
                .shadow(color: color, radius: 4)
                .offset(x: size * 0.17, y: -size * 0.15)
                .scaleEffect(blipPulse ? 1.25 : 0.75)

            Circle()
                .fill(color)
                .frame(width: 3.2, height: 3.2)
                .shadow(color: color, radius: 3.5)
                .offset(x: -size * 0.18, y: size * 0.14)
                .scaleEffect(blipPulse ? 0.75 : 1.25)

            // Center beacon
            Circle()
                .fill(Color.white)
                .frame(width: 4.2, height: 4.2)
                .shadow(color: color, radius: 4)
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.linear(duration: fast ? 1.25 : 2.6).repeatForever(autoreverses: false)) {
                angle = 360
            }
            withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) {
                blipPulse = true
            }
        }
    }
}

// MARK: - Live Telemetry ECG Traveling Pulse Wave

struct LiveECGSignalStrip: View {
    var color: Color = ProspectraPalette.modernGreen
    var height: CGFloat = 18

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { timeline in
            Canvas { context, size in
                let t = timeline.date.timeIntervalSinceReferenceDate * 2.4
                var path = Path()
                let midY = size.height * 0.5
                let steps = max(28, Int(size.width / 2.5))
                for s in 0...steps {
                    let frac = Double(s) / Double(steps)
                    let x = CGFloat(frac) * size.width
                    let waveCenter = fmod(t, 1.4) - 0.2
                    let dist = (frac - waveCenter) * 9.5
                    let envelope = exp(-dist * dist)
                    let spike = sin(dist * 7.5) * envelope * Double(size.height * 0.44)
                    let pt = CGPoint(x: x, y: midY - CGFloat(spike))
                    if s == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
                }
                context.stroke(
                    path,
                    with: .linearGradient(
                        Gradient(colors: [color.opacity(0.18), color, Color.white, color.opacity(0.25)]),
                        startPoint: .zero,
                        endPoint: CGPoint(x: size.width, y: 0)
                    ),
                    lineWidth: 1.6
                )
            }
        }
        .frame(height: height)
        .allowsHitTesting(false)
    }
}

// MARK: - 5-Stage Illuminated Pipeline Constellation Rail

struct PipelineConstellationRail: View {
    let activeIndex: Int
    let isFinished: Bool
    let isSuccess: Bool

    private let stages: [(String, String)] = [
        ("Discover", "magnifyingglass"),
        ("Audit", "globe"),
        ("Reviews", "star.fill"),
        ("Emails", "at"),
        ("Drafts", "sparkles"),
    ]

    var body: some View {
        HStack(spacing: 0) {
            ForEach(0..<stages.count, id: \.self) { idx in
                let done = isFinished ? isSuccess : (idx < activeIndex)
                let current = !isFinished && idx == activeIndex

                VStack(spacing: 5) {
                    ZStack {
                        if current {
                            OrbitalRadarRing(size: 28, color: ProspectraPalette.modernGreen)
                        } else {
                            Circle()
                                .fill(done ? ProspectraPalette.modernGreen : Color.white.opacity(0.08))
                                .frame(width: 26, height: 26)
                                .overlay(
                                    Circle()
                                        .strokeBorder(
                                            done ? ProspectraPalette.modernGreen : Color.white.opacity(0.16),
                                            lineWidth: 0.9
                                        )
                                )
                        }
                        Image(systemName: done ? "checkmark" : stages[idx].1)
                            .font(.system(size: 10, weight: .black))
                            .foregroundStyle(done ? Color.black : (current ? .white : ProspectraPalette.textMuted))
                    }
                    .frame(width: 28, height: 28)

                    Text(stages[idx].0)
                        .font(.system(size: 9.5, weight: (done || current) ? .bold : .medium, design: .rounded))
                        .foregroundStyle(done ? ProspectraPalette.modernGreen : (current ? .white : ProspectraPalette.textMuted))
                }

                if idx < stages.count - 1 {
                    Rectangle()
                        .fill(
                            (isFinished && isSuccess) || idx < activeIndex
                                ? ProspectraPalette.modernGreen
                                : Color.white.opacity(0.12)
                        )
                        .frame(height: 1.6)
                        .frame(maxWidth: .infinity)
                        .padding(.bottom, 14)
                        .animation(.spring(response: 0.4, dampingFraction: 0.8), value: activeIndex)
                }
            }
        }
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
    var size: CGFloat = 28
    var color: Color = .white
    @State private var spinA = false
    @State private var spinB = false

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(0.14), lineWidth: 1.3)
            Circle()
                .trim(from: 0.0, to: 0.62)
                .stroke(
                    AngularGradient(colors: [.clear, color.opacity(0.35), color], center: .center),
                    style: StrokeStyle(lineWidth: 2.0, lineCap: .round)
                )
                .rotationEffect(.degrees(spinA ? 360 : 0))
            Circle()
                .trim(from: 0.1, to: 0.45)
                .stroke(color.opacity(0.75), style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
                .frame(width: size * 0.66, height: size * 0.66)
                .rotationEffect(.degrees(spinB ? -360 : 0))
            Circle()
                .fill(color)
                .frame(width: 4.5, height: 4.5)
        }
        .frame(width: size, height: size)
        .onAppear {
            withAnimation(.linear(duration: 1.15).repeatForever(autoreverses: false)) { spinA = true }
            withAnimation(.linear(duration: 1.75).repeatForever(autoreverses: false)) { spinB = true }
        }
    }
}

// MARK: - Live Instant Client Hunt Orbital Telemetry Banner

struct InstantHuntLiveOverlay: View {
    @State private var phaseIdx = 0
    @State private var sweepX: CGFloat = -0.75

    private let steps = [
        "SWEEPING 24H WEB & MOBILE APP BUYERS",
        "SNIPING 4★+ BROKEN & SSL-DEAD SITES",
        "VERIFYING LIVE WHATSAPP NUMBERS",
        "DRAFTING PERSONALIZED AI OUTREACH"
    ]
    private let timer = Timer.publish(every: 1.45, on: .main, in: .common).autoconnect()

    var body: some View {
        HStack(spacing: 12) {
            OrbitalRadarRing(size: 30, color: .white)

            VStack(alignment: .leading, spacing: 6) {
                Text(steps[phaseIdx % steps.count])
                    .font(.system(size: 10.5, weight: .bold, design: .rounded))
                    .tracking(1.3)
                    .foregroundStyle(.white)
                    .contentTransition(.numericText())

                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.white.opacity(0.10))
                        Capsule()
                            .fill(
                                LinearGradient(
                                    colors: [.clear, .white, .clear],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                )
                            )
                            .frame(width: geo.size.width * 0.42)
                            .offset(x: sweepX * geo.size.width)
                    }
                }
                .frame(height: 2.5)
                .clipShape(Capsule())
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .liquidGlassCard(radius: 16)
        .onAppear {
            withAnimation(.easeInOut(duration: 1.05).repeatForever(autoreverses: true)) {
                sweepX = 0.85
            }
        }
        .onReceive(timer) { _ in
            withAnimation(.easeInOut(duration: 0.3)) {
                phaseIdx += 1
            }
        }
    }
}

// MARK: - Expanding Radar Sonar Ripples (Modern Green Accent)

struct RadarRippleRings: View {
    var color: Color = ProspectraPalette.modernGreen
    var size: CGFloat = 46
    @State private var rippleA = false
    @State private var rippleB = false

    var body: some View {
        ZStack {
            Circle()
                .stroke(color.opacity(rippleA ? 0.0 : 0.55), lineWidth: 1.5)
                .frame(width: size, height: size)
                .scaleEffect(rippleA ? 2.0 : 0.7)
            Circle()
                .stroke(color.opacity(rippleB ? 0.0 : 0.45), lineWidth: 1.2)
                .frame(width: size, height: size)
                .scaleEffect(rippleB ? 2.0 : 0.7)
        }
        .allowsHitTesting(false)
        .onAppear {
            withAnimation(.easeOut(duration: 1.9).repeatForever(autoreverses: false)) {
                rippleA = true
            }
            withAnimation(.easeOut(duration: 1.9).delay(0.95).repeatForever(autoreverses: false)) {
                rippleB = true
            }
        }
    }
}

// MARK: - Dual-Comet Animated Emerald/Silver Perimeter Light Beam

struct AnimatedBorderBeam: View {
    var cornerRadius: CGFloat = 26
    var color: Color = ProspectraPalette.modernGreen
    var initialAngle: Double = 0
    var duration: Double = 5.4
    @State private var angle: Double = 0

    var body: some View {
        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            .strokeBorder(
                AngularGradient(
                    gradient: Gradient(colors: [
                        .clear,
                        color.opacity(0.08),
                        color.opacity(0.70),
                        Color.white.opacity(0.92),
                        color.opacity(0.25),
                        .clear,
                        .clear,
                        Color.white.opacity(0.08),
                        Color.white.opacity(0.42),
                        color.opacity(0.22),
                        .clear,
                    ]),
                    center: .center,
                    angle: .degrees(initialAngle + angle)
                ),
                lineWidth: 1.35
            )
            .allowsHitTesting(false)
            .onAppear {
                withAnimation(.linear(duration: duration).repeatForever(autoreverses: false)) {
                    angle = 360
                }
            }
    }
}

// MARK: - 120Hz Zero-CPU GPU CoreAnimation Progress Bar (Silky Shimmer + Breathing Comet Tip)

struct LiquidPlasmaProgressBar: View {
    let progress: Double
    @State private var sweep: CGFloat = -0.45
    @State private var haloPulse = false

    var body: some View {
        GeometryReader { geo in
            let clamped = min(max(progress, 0.0), 1.0)
            let fillW = max(10, geo.size.width * clamped)

            ZStack(alignment: .leading) {
                Capsule()
                    .fill(Color.white.opacity(0.11))

                Capsule()
                    .fill(
                        LinearGradient(
                            colors: [
                                ProspectraPalette.modernGreenDeep,
                                ProspectraPalette.modernGreen,
                                ProspectraPalette.modernGreenMint
                            ],
                            startPoint: .leading,
                            endPoint: .trailing
                        )
                    )
                    .frame(width: fillW)
                    .shadow(color: ProspectraPalette.modernGreen.opacity(0.40), radius: 6)
                    .overlay(alignment: .leading) {
                        Capsule()
                            .fill(
                                LinearGradient(
                                    colors: [.clear, Color.white.opacity(0.75), .clear],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                )
                            )
                            .frame(width: max(30, fillW * 0.34))
                            .offset(x: sweep * fillW)
                    }
                    .clipShape(Capsule())
                    .overlay(alignment: .trailing) {
                        ZStack {
                            Circle()
                                .fill(ProspectraPalette.modernGreen.opacity(haloPulse ? 0.50 : 0.14))
                                .frame(width: haloPulse ? 15 : 8.5, height: haloPulse ? 15 : 8.5)
                            Circle()
                                .fill(Color.white)
                                .frame(width: 6.5, height: 6.5)
                                .shadow(color: ProspectraPalette.modernGreen, radius: 5)
                        }
                    }
            }
        }
        .frame(height: 6)
        .onAppear {
            withAnimation(.easeInOut(duration: 2.1).repeatForever(autoreverses: false)) {
                sweep = 1.25
            }
            withAnimation(.easeInOut(duration: 1.25).repeatForever(autoreverses: true)) {
                haloPulse = true
            }
        }
    }
}

// MARK: - Minimal 4-Bar Live Signal Equalizer (Raycast / Linear Motion)

struct LiveSignalWave: View {
    var color: Color = ProspectraPalette.modernGreen
    var active: Bool = true
    @State private var phase = false

    private let heights: [CGFloat] = [4, 10, 6, 11]
    private let altHeights: [CGFloat] = [9, 5, 11, 4]

    var body: some View {
        HStack(alignment: .center, spacing: 2) {
            ForEach(0..<4, id: \.self) { i in
                Capsule()
                    .fill(color)
                    .frame(
                        width: 2.2,
                        height: active ? (phase ? altHeights[i] : heights[i]) : 3.5
                    )
                    .animation(
                        active
                            ? .easeInOut(duration: 0.55 + Double(i) * 0.14).repeatForever(autoreverses: true)
                            : .easeOut(duration: 0.25),
                        value: phase
                    )
            }
        }
        .frame(height: 12)
        .onAppear {
            phase = true
        }
    }
}

// MARK: - Gentle Floating / Breathing Motion for Feature Icons

struct FloatingIconModifier: ViewModifier {
    var amplitude: CGFloat = 2.5
    var duration: Double = 2.4
    @State private var lift = false

    func body(content: Content) -> some View {
        content
            .offset(y: lift ? -amplitude : amplitude)
            .scaleEffect(lift ? 1.05 : 0.98)
            .onAppear {
                withAnimation(.easeInOut(duration: duration).repeatForever(autoreverses: true)) {
                    lift = true
                }
            }
    }
}

extension View {
    func floatingIcon(amplitude: CGFloat = 2.5, duration: Double = 2.4) -> some View {
        modifier(FloatingIconModifier(amplitude: amplitude, duration: duration))
    }
}

// MARK: - Flying Paperplane Dispatch Animation (Triggered on Send Email)

struct PaperplaneFlightOverlay: View {
    let trigger: Int
    @State private var progress: CGFloat = 0
    @State private var visible = false

    var body: some View {
        ZStack {
            if visible {
                Image(systemName: "paperplane.fill")
                    .font(.system(size: 32, weight: .bold))
                    .foregroundStyle(ProspectraPalette.modernGreen)
                    .shadow(color: ProspectraPalette.modernGreen.opacity(0.8), radius: 14)
                    .scaleEffect(0.75 + 0.65 * sin(Double(progress) * .pi))
                    .rotationEffect(.degrees(-12 + Double(progress) * -18))
                    .offset(
                        x: -140 + progress * 310,
                        y: 120 - progress * 290
                    )
                    .opacity(Double(1.0 - max(0, progress - 0.65) / 0.35))
            }
        }
        .allowsHitTesting(false)
        .onChange(of: trigger) { _, _ in
            progress = 0
            visible = true
            withAnimation(.easeInOut(duration: 0.72)) {
                progress = 1.0
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.78) {
                visible = false
            }
        }
    }
}

// MARK: - Reusable 1-Tap In-App Email Sender Sheet

struct QuickSendEmailSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    let draft: QuickEmailDraft
    let onSent: (String) -> Void

    @State private var toEmail: String = ""
    @State private var subject: String = ""
    @State private var bodyText: String = ""
    @State private var isSending = false
    @State private var errorText: String?
    @State private var sendFlight = 0

    var body: some View {
        NavigationStack {
            ZStack {
                ProspectraBackdrop()

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 15) {
                        HStack(spacing: 12) {
                            BrandAvatarView(name: draft.businessName, size: 42)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Send Direct Email")
                                    .font(.system(size: 16, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                                Text("From mhide.dev@gmail.com → \(draft.businessName)")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(ProspectraPalette.textSecondary)
                                    .lineLimit(1)
                            }
                            Spacer()
                        }
                        .designerCard(radius: 18, padding: 14)

                        VStack(alignment: .leading, spacing: 6) {
                            Text("TO")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                .tracking(1.2)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextField("client@business.com", text: $toEmail)
                                .keyboardType(.emailAddress)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .font(.system(size: 14.5, weight: .medium))
                                .foregroundStyle(.white)
                                .padding(13)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("SUBJECT")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                .tracking(1.2)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextField("Subject", text: $subject)
                                .font(.system(size: 14.5, weight: .semibold))
                                .foregroundStyle(.white)
                                .padding(13)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("MESSAGE")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                .tracking(1.2)
                                .foregroundStyle(ProspectraPalette.textMuted)
                            TextEditor(text: $bodyText)
                                .font(.system(size: 14.5))
                                .foregroundStyle(.white)
                                .scrollContentBackground(.hidden)
                                .frame(minHeight: 190)
                                .padding(12)
                                .background(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .fill(ProspectraPalette.surfaceHigh)
                                )
                        }

                        if let errorText {
                            Text(errorText)
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(ProspectraPalette.coral)
                        }

                        Button {
                            sendNow()
                        } label: {
                            HStack(spacing: 8) {
                                if isSending {
                                    ProgressView().tint(.black)
                                } else {
                                    Image(systemName: "paperplane.fill")
                                        .font(.system(size: 13.5, weight: .bold))
                                }
                                Text(isSending ? "Sending Email…" : "Send Email Now")
                                    .font(.system(size: 15, weight: .bold, design: .rounded))
                            }
                            .foregroundStyle(Color.black)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14.5)
                            .background(Capsule().fill(ProspectraPalette.modernGreenGradient))
                            .metallicShimmer()
                        }
                        .buttonStyle(TactileButtonStyle())
                        .disabled(isSending || toEmail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    .padding(18)
                }

                PaperplaneFlightOverlay(trigger: sendFlight)
            }
            .navigationTitle("Quick Send")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
            }
        }
        .onAppear {
            toEmail = draft.initialTo
            subject = draft.initialSubject
            bodyText = draft.initialBody
        }
    }

    private func sendNow() {
        let cleanTo = toEmail
            .replacingOccurrences(of: " ", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        guard cleanTo.contains("@"), cleanTo.contains(".") else {
            Haptics.error()
            errorText = "Enter a valid email address with no spaces."
            return
        }
        Haptics.send()
        isSending = true
        errorText = nil
        Task {
            do {
                let res = try await api.quickSendEmail(
                    leadId: draft.leadId,
                    toEmail: cleanTo,
                    subject: subject,
                    body: bodyText
                )
                sendFlight += 1
                Haptics.success()
                try? await Task.sleep(nanoseconds: 450_000_000)
                let note = res.statusNote ?? (res.queued == true ? "Queued for 24/7 Gmail delivery!" : "Sent live to \(res.sentTo)!")
                onSent(note)
                dismiss()
            } catch {
                Haptics.error()
                errorText = error.localizedDescription
            }
            isSending = false
        }
    }
}

// MARK: - Haptics + Synchronized Studio Sound Effects

enum Haptics {
    static func tap() {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        Task { @MainActor in SoundEngine.shared.tap() }
    }
    static func tick() {
        UISelectionFeedbackGenerator().selectionChanged()
        Task { @MainActor in SoundEngine.shared.tap() }
    }
    static func impact() {
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        Task { @MainActor in SoundEngine.shared.tap() }
    }
    static func send() {
        UIImpactFeedbackGenerator(style: .heavy).impactOccurred()
        Task { @MainActor in SoundEngine.shared.send() }
    }
    static func success() {
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        Task { @MainActor in SoundEngine.shared.success() }
    }
    static func warning() {
        UINotificationFeedbackGenerator().notificationOccurred(.warning)
        Task { @MainActor in SoundEngine.shared.delete() }
    }
    static func error() {
        UINotificationFeedbackGenerator().notificationOccurred(.error)
        Task { @MainActor in SoundEngine.shared.error() }
    }
}
