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
    @State private var showSplash = true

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
                                .combined(with: .scale(scale: 0.97)),
                            removal: .opacity.combined(with: .scale(scale: 0.97))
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
            .overlay {
                if showSplash {
                    ProspectraSplashOverlay(isShowing: $showSplash)
                        .transition(.opacity.combined(with: .scale(scale: 1.04)))
                }
            }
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
