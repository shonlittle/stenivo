// Which audio processes belong to an app (M23, D67).

/// An app's own process, or one of its helpers: Chrome plays sound from
/// `com.google.Chrome.helper`, and Electron apps do the same. The dot keeps
/// look-alikes such as `com.google.ChromeX` out.
public func belongs(_ process: String, to app: String) -> Bool {
    !app.isEmpty && (process == app || process.hasPrefix(app + "."))
}

/// The app a process belongs to; the most specific one when several match.
public func owner(of process: String, among apps: [String]) -> String? {
    apps.filter { belongs(process, to: $0) }.max { $0.count < $1.count }
}

/// Safari plays through a WebKit process and FaceTime through a system one,
/// both shared, so choosing them would record silence.
public func canBeSeparated(_ app: String) -> Bool {
    !["com.apple.Safari", "com.apple.FaceTime"].contains { belongs(app, to: $0) }
}

/// Counts the seconds the chosen app has not played while another app did.
public struct AppWatch {
    public enum Event: Equatable { case silentWhilePlaying, gone, heard }

    private let limit: Int
    private var seconds = 0
    private var reported: Event?

    public init(limit: Int) { self.limit = limit }

    /// Call once a second. Returns an event only when the situation changes.
    public mutating func tick(running: Bool, playing: Bool, othersPlaying: Bool) -> Event? {
        let problem: Event? = !running ? .gone : (!playing && othersPlaying ? .silentWhilePlaying : nil)
        guard let problem else {
            seconds = 0
            // A pause in the other app's sound proves nothing; only the chosen app does.
            guard reported != nil, playing else { return nil }
            reported = nil
            return .heard
        }
        seconds += 1
        guard seconds >= limit, reported != problem else { return nil }
        reported = problem
        return problem
    }
}
