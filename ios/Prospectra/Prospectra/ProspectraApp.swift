import SwiftUI
import BackgroundTasks

@main
struct ProspectraApp: App {
    @StateObject private var api = APIClient()
    @State private var selectedTab = 0
    @State private var previousTab = 0
    @State private var telemetryRoute: TelemetryRoute?
    @State private var queueBadge = 0
    @State private var inboxBadge = 0

    private static let bgRefreshId = "com.mhide.prospectra.refresh"

    init() {
        Self.registerBackgroundRefresh()
    }

    var body: some Scene {
        WindowGroup {
            Group {
                if api.isAuthenticated {
                    ZStack(alignment: .bottom) {
                        let tabTransition: AnyTransition = .asymmetric(
                            insertion: .move(edge: selectedTab >= previousTab ? .trailing : .leading)
                                .combined(with: .opacity)
                                .combined(with: .scale(scale: 0.925)),
                            removal: .opacity.combined(with: .scale(scale: 0.945))
                        )

                        ZStack {
                            switch selectedTab {
                            case 0:
                                OverviewView(
                                    selectedTab: $selectedTab,
                                    telemetryRoute: $telemetryRoute,
                                    queueBadge: $queueBadge,
                                    inboxBadge: $inboxBadge
                                )
                                .transition(tabTransition)
                            case 1:
                                QueueView()
                                    .transition(tabTransition)
                            case 2:
                                LeadsView(telemetryRoute: $telemetryRoute)
                                    .transition(tabTransition)
                            case 3:
                                InboxView()
                                    .transition(tabTransition)
                            default:
                                SettingsView()
                                    .transition(tabTransition)
                            }
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .animation(.spring(response: 0.38, dampingFraction: 0.82), value: selectedTab)
                        .onChange(of: selectedTab) { oldVal, _ in
                            previousTab = oldVal
                        }

                        FloatingCapsuleDock(
                            selectedTab: $selectedTab,
                            queueBadge: queueBadge,
                            inboxBadge: inboxBadge
                        )
                    }
                    .overlay(alignment: .top) {
                        if let alert = api.islandAlert {
                            HStack(spacing: 8) {
                                LiveSignalWave(color: ProspectraPalette.modernGreen, active: true)
                                Text(alert)
                                    .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .lineLimit(1)
                            }
                            .padding(.horizontal, 16)
                            .padding(.vertical, 9)
                            .liquidGlassCapsule(interactive: false)
                            .shadow(color: .black.opacity(0.45), radius: 14, x: 0, y: 6)
                            .padding(.top, 8)
                            .transition(.move(edge: .top).combined(with: .opacity).combined(with: .scale(scale: 0.92)))
                        }
                    }
                    .ignoresSafeArea(.keyboard, edges: .bottom)
                    .transition(.opacity.combined(with: .scale(scale: 0.97)))
                    .onAppear {
                        NotificationManager.shared.requestPermission()
                        Self.scheduleBackgroundRefresh()
                    }
                } else {
                    LoginView()
                        .transition(.opacity)
                }
            }
            .animation(.spring(response: 0.45, dampingFraction: 0.85), value: api.isAuthenticated)
            .environmentObject(api)
            .preferredColorScheme(.dark)
            .tint(ProspectraPalette.cobalt)
        }
    }

    private static func registerBackgroundRefresh() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: bgRefreshId, using: nil) { task in
            guard let refreshTask = task as? BGAppRefreshTask else {
                task.setTaskCompleted(success: false)
                return
            }
            scheduleBackgroundRefresh()
            let work = Task {
                let client = await MainActor.run { APIClient() }
                if await client.isAuthenticated, let ov = try? await client.fetchOverview() {
                    await MainActor.run {
                        NotificationManager.shared.processOverviewDelta(ov)
                    }
                    refreshTask.setTaskCompleted(success: true)
                } else {
                    refreshTask.setTaskCompleted(success: false)
                }
            }
            refreshTask.expirationHandler = { work.cancel() }
        }
    }

    private static func scheduleBackgroundRefresh() {
        let request = BGAppRefreshTaskRequest(identifier: bgRefreshId)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }
}
