import Foundation
import UserNotifications

@MainActor
final class NotificationManager: NSObject, UNUserNotificationCenterDelegate {
    static let shared = NotificationManager()

    private let defaults = UserDefaults.standard
    private let kLastReplies = "prospectra.lastReplies"
    private let kLastDrafts = "prospectra.lastDrafts"
    private let kLastSent = "prospectra.lastSent"
    private let kLastBreaker = "prospectra.lastBreaker"
    private let kLastDraftAlertAt = "prospectra.lastDraftAlertAt"
    private let kLastSentAlertAt = "prospectra.lastSentAlertAt"

    override init() {
        super.init()
        UNUserNotificationCenter.current().delegate = self
    }

    func requestPermission() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in }
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        // Silent in foreground when already looking at the app; only banner + subtle badge
        completionHandler([.banner, .badge])
    }

    func processOverviewDelta(_ overview: OverviewResponse) {
        let replies = overview.funnel.replied
        let drafts = overview.funnel.draftsWaiting
        let sent = overview.status.sentToday
        let breaker = overview.status.circuitBreakerTripped
        let now = Date().timeIntervalSince1970

        let hadBaseline = defaults.bool(forKey: "prospectra.hasBaseline")
        let prevReplies = defaults.integer(forKey: kLastReplies)
        let prevDrafts = defaults.integer(forKey: kLastDrafts)
        let prevSent = defaults.integer(forKey: kLastSent)
        let prevBreaker = defaults.bool(forKey: kLastBreaker)
        let lastDraftAlert = defaults.double(forKey: kLastDraftAlertAt)
        let lastSentAlert = defaults.double(forKey: kLastSentAlertAt)

        if hadBaseline {
            // High priority: always alert immediately on real client replies
            if replies > prevReplies {
                schedule(
                    id: "reply-\(replies)",
                    title: "Client Replied",
                    body: "\(replies - prevReplies) new reply waiting in Inbox."
                )
            }
            // High priority: immediate safety alert
            if breaker && !prevBreaker {
                schedule(
                    id: "breaker-tripped",
                    title: "Send Guard Paused",
                    body: overview.status.circuitBreakerReason ?? "Auto-paused to protect sender health."
                )
            }
            // Low-noise throttled updates (max once per 30 min) so it never spams
            if drafts >= prevDrafts + 3 && (now - lastDraftAlert) > 1800 {
                defaults.set(now, forKey: kLastDraftAlertAt)
                schedule(
                    id: "drafts-digest",
                    title: "\(drafts) Drafts Ready",
                    body: "New outreach sequences are ready to swipe in Queue.",
                    playChime: false
                )
            }
            if sent > prevSent && (now - lastSentAlert) > 3600 {
                defaults.set(now, forKey: kLastSentAlertAt)
                schedule(
                    id: "sent-digest",
                    title: "Daily Send Progress",
                    body: "\(sent)/\(overview.status.dailyCap) emails dispatched today.",
                    playChime: false
                )
            }
        }

        defaults.set(true, forKey: "prospectra.hasBaseline")
        defaults.set(replies, forKey: kLastReplies)
        defaults.set(drafts, forKey: kLastDrafts)
        defaults.set(sent, forKey: kLastSent)
        defaults.set(breaker, forKey: kLastBreaker)

        UNUserNotificationCenter.current().setBadgeCount(replies > 0 ? replies : drafts)
    }

    func sendTestNotification() {
        schedule(
            id: "test-\(UUID().uuidString)",
            title: "Prospectra Smart Alerts",
            body: "Priority replies & safety alerts active — spam throttled."
        )
    }

    private func schedule(id: String, title: String, body: String, playChime: Bool = true) {
        if playChime {
            SoundEngine.shared.notify()
        }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        if playChime {
            if Bundle.main.url(forResource: "notify", withExtension: "wav") != nil {
                content.sound = UNNotificationSound(named: UNNotificationSoundName("notify.wav"))
            } else {
                content.sound = .default
            }
        }
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 0.5, repeats: false)
        let req = UNNotificationRequest(identifier: id, content: content, trigger: trigger)
        UNUserNotificationCenter.current().add(req)
    }
}
