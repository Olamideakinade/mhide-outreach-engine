import SwiftUI
import BackgroundTasks

@main
struct ProspectraApp: App {
    @StateObject private var api = APIClient()
    @State private var selectedTab = 0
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
                    ZStack {
                        ZStack {
                            switch selectedTab {
                            case 0:
                                OverviewView(
                                    selectedTab: $selectedTab,
                                    telemetryRoute: $telemetryRoute,
                                    queueBadge: $queueBadge,
                                    inboxBadge: $inboxBadge
                                )
                                .transition(.opacity.combined(with: .scale(scale: 0.985)))
                            case 1:
                                QueueView()
                                    .transition(.opacity.combined(with: .scale(scale: 0.985)))
                            case 2:
                                LeadsView(telemetryRoute: $telemetryRoute)
                                    .transition(.opacity.combined(with: .scale(scale: 0.985)))
                            case 3:
                                InboxView()
                                    .transition(.opacity.combined(with: .scale(scale: 0.985)))
                            default:
                                SettingsView()
                                    .transition(.opacity.combined(with: .scale(scale: 0.985)))
                            }
                        }
                        .padding(.top, 44)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .animation(.spring(response: 0.32, dampingFraction: 0.86), value: selectedTab)

                        // Spectacular Morphing Dynamic Island HUD pinned at top
                        VStack {
                            DynamicIslandHUD(selectedTab: $selectedTab)
                                .padding(.top, 4)
                            Spacer()
                        }

                        // Sleek Floating Capsule Dock pinned at bottom
                        VStack {
                            Spacer()
                            FloatingCapsuleDock(
                                selectedTab: $selectedTab,
                                queueBadge: queueBadge,
                                inboxBadge: inboxBadge
                            )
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
