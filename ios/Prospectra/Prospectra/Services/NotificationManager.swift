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
        Task { @MainActor in
            SoundEngine.shared.notify()
        }
        completionHandler([.banner, .badge, .sound])
    }

    func processOverviewDelta(_ overview: OverviewResponse) {
        let replies = overview.funnel.replied
        let drafts = overview.funnel.draftsWaiting
        let sent = overview.status.sentToday
        let breaker = overview.status.circuitBreakerTripped

        let hadBaseline = defaults.bool(forKey: "prospectra.hasBaseline")
        let prevReplies = defaults.integer(forKey: kLastReplies)
        let prevDrafts = defaults.integer(forKey: kLastDrafts)
        let prevSent = defaults.integer(forKey: kLastSent)
        let prevBreaker = defaults.bool(forKey: kLastBreaker)

        if hadBaseline {
            if replies > prevReplies {
                schedule(
                    id: "reply-\(replies)",
                    title: "New Client Reply!",
                    body: "You have \(replies - prevReplies) new reply in Prospectra Inbox. Open now to respond fast."
                )
            }
            if drafts > prevDrafts {
                schedule(
                    id: "drafts-\(drafts)",
                    title: "New Drafts Ready",
                    body: "\(drafts) outreach draft(s) are waiting in your Prospectra Queue."
                )
            }
            if sent > prevSent {
                schedule(
                    id: "sent-\(sent)",
                    title: "Emails Dispatched",
                    body: "Prospectra sent \(sent - prevSent) live email(s) (\(sent)/\(overview.status.dailyCap) today)."
                )
            }
            if breaker && !prevBreaker {
                schedule(
                    id: "breaker-tripped",
                    title: "Bounce Guard Triggered",
                    body: overview.status.circuitBreakerReason ?? "Sending auto-paused to protect deliverability."
                )
            }
        }

        defaults.set(true, forKey: "prospectra.hasBaseline")
        defaults.set(replies, forKey: kLastReplies)
        defaults.set(drafts, forKey: kLastDrafts)
        defaults.set(sent, forKey: kLastSent)
        defaults.set(breaker, forKey: kLastBreaker)

        UNUserNotificationCenter.current().setBadgeCount(drafts)
    }

    func sendTestNotification() {
        schedule(
            id: "test-\(UUID().uuidString)",
            title: "Prospectra Alerts Active",
            body: "Sound effects and push alerts are working cleanly on your iPhone."
        )
    }

    private func schedule(id: String, title: String, body: String) {
        SoundEngine.shared.notify()
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        if Bundle.main.url(forResource: "notify", withExtension: "wav") != nil {
            content.sound = UNNotificationSound(named: UNNotificationSoundName("notify.wav"))
        } else {
            content.sound = .default
        }
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 1, repeats: false)
        let req = UNNotificationRequest(identifier: id, content: content, trigger: trigger)
        UNUserNotificationCenter.current().add(req)
    }
}
