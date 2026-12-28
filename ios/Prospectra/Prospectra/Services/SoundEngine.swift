import AVFoundation
import Foundation

// MARK: - Studio-Clean In-App Sound Effects Engine (Zero External Dependencies)
// Uses AVAudioSession .ambient so sounds blend softly and never interrupt music/podcasts.

@MainActor
final class SoundEngine {
    static let shared = SoundEngine()

    private let defaults = UserDefaults.standard
    private let kEnabled = "prospectra.sfxEnabled"
    private var players: [String: AVAudioPlayer] = [:]

    var isEnabled: Bool {
        get {
            if defaults.object(forKey: kEnabled) == nil { return true }
            return defaults.bool(forKey: kEnabled)
        }
        set {
            defaults.set(newValue, forKey: kEnabled)
        }
    }

    private init() {
        configureAudioSession()
        preload(["tap", "success", "send", "notify", "delete", "error"])
    }

    private func configureAudioSession() {
        try? AVAudioSession.sharedInstance().setCategory(.ambient, options: [.mixWithOthers])
        try? AVAudioSession.sharedInstance().setActive(true, options: .notifyOthersOnDeactivation)
    }

    private func preload(_ names: [String]) {
        for name in names {
            if let url = Bundle.main.url(forResource: name, withExtension: "wav") {
                if let p = try? AVAudioPlayer(contentsOf: url) {
                    p.volume = name == "tap" ? 0.35 : 0.65
                    p.prepareToPlay()
                    players[name] = p
                }
            }
        }
    }

    func play(_ name: String) {
        guard isEnabled else { return }
        if let player = players[name] {
            player.currentTime = 0
            player.play()
        } else if let url = Bundle.main.url(forResource: name, withExtension: "wav"),
                  let p = try? AVAudioPlayer(contentsOf: url) {
            p.volume = name == "tap" ? 0.35 : 0.65
            p.play()
            players[name] = p
        }
    }

    func tap() { play("tap") }
    func success() { play("success") }
    func send() { play("send") }
    func notify() { play("notify") }
    func delete() { play("delete") }
    func error() { play("error") }
}
