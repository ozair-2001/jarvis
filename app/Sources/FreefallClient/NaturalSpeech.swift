import Foundation

/// Spoken replies in a natural Irish voice, "Jenny (Dioco)": Chatterbox Turbo
/// run by a small helper on this Mac (app/Resources/natural_voice.py). No key,
/// no network. A sentence takes one or two seconds to begin. scripts/install_natural_voice.sh puts it in place; without it, or
/// when it fails, the Mac's own Irish voice speaks.
public final class NaturalSpeech: SpeechEngine {
    public let name = "natural"
    /// The licence asks that the voice is called this.
    public static let voiceName = "Jenny (Dioco)"
    static let sampleRate = 24_000.0
    /// Starting the player and wireless earphones add to the room's echo.
    static let tailSeconds: TimeInterval = 0.8
    static let macVoice = "com.apple.voice.super-compact.en-IE.Moira"

    /// The files the voice needs.
    public struct Install: Equatable, Sendable {
        public var python: String, script: String, model: String
        public init(python: String, script: String, model: String) {
            self.python = python
            self.script = script
            self.model = model
        }

        /// The installed voice, or nil.
        public static var found: Install? {
            let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("Freefall/irish-voice")
            let i = Install(python: dir.appendingPathComponent("venv/bin/python").path,
                            script: dir.appendingPathComponent("natural_voice.py").path,
                            model: dir.appendingPathComponent("model").path)
            let all = [i.python, i.script, i.model + "/model.safetensors", i.model + "/conds.safetensors"]
            return all.allSatisfy { FileManager.default.fileExists(atPath: $0) } ? i : nil
        }
    }

    let sink: PCMSink
    let fallback: SpeechEngine?
    /// The player is only touched here, so stop and new sound never cross.
    private let player = DispatchQueue(label: "freefall.natural-voice.player")
    private let writer = DispatchQueue(label: "freefall.natural-voice.writer")
    private let lock = NSLock()
    private let clock: @Sendable () -> TimeInterval
    private var speed: Double
    private var nextID: UInt32 = 1
    private var firstWanted: UInt32 = 1  // earlier lines were stopped
    private var pending: [(id: UInt32, text: String)] = []
    private var playsUntil: TimeInterval = 0
    private var failed = false
    private var process: Process?
    private var input: FileHandle?

    /// One helper for the app: it takes three seconds to load and 600 MB, so a
    /// changed speed or a new session keeps it. Weak: another voice ends it.
    private static weak var shared: NaturalSpeech?

    /// Main thread only.
    static func make(rate: Double, install: Install? = .found) -> NaturalSpeech? {
        guard let install else { return nil }
        if let s = shared, !s.lock.withLock({ s.failed }) {
            s.setRate(rate)
            return s
        }
        let s = NaturalSpeech(install: install, rate: rate, sink: VoicePlayer(sampleRate: sampleRate),
                              fallback: SystemSpeech(voice: macVoice, rate: rate))
        shared = s
        return s
    }

    init(install: Install, rate: Double = 0.5, sink: PCMSink, fallback: SpeechEngine?,
         clock: @escaping @Sendable () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.clock = clock
        self.sink = sink
        self.fallback = fallback
        speed = Self.speed(rate)
        launch(install)
    }

    deinit {
        try? input?.close()  // the helper ends with its input
        process?.terminate()
    }

    /// 0.5 is normal, 0 half and 1 double speed, as for the cloud voice.
    static func speed(_ rate: Double) -> Double { pow(2, (min(1, max(0, rate)) - 0.5) * 2) }

    func setRate(_ rate: Double) { lock.withLock { speed = Self.speed(rate) } }

    public var audible: Bool? {
        let now = clock()
        return lock.withLock { now < playsUntil + Self.tailSeconds } || fallback?.audible == true
    }

    public var preparing: Bool {
        let now = clock()
        return lock.withLock { !pending.isEmpty && now >= playsUntil + Self.tailSeconds }
    }

    public func speak(_ text: String) {
        let t = String(text.trimmingCharacters(in: .whitespacesAndNewlines).prefix(4_000))
        guard !t.isEmpty else { return }
        guard Self.readable(t) else { fallback?.speak(t); return }
        let job: (FileHandle, Data)? = lock.withLock {
            guard !failed, let input else { return nil }
            let id = nextID
            nextID += 1
            guard var line = try? JSONSerialization.data(withJSONObject: ["id": Int(id), "text": t, "speed": speed]) else { return nil }
            line.append(10)
            pending.append((id, t))
            return (input, line)
        }
        guard let (input, line) = job else { fallback?.speak(t); return }
        writer.async { try? input.write(contentsOf: line) }  // a dead helper is noticed by the reader
    }

    public func stop() {
        lock.withLock {
            firstWanted = nextID
            pending.removeAll()
            playsUntil = min(playsUntil, clock())
        }
        player.async { [sink] in sink.flush() }
        fallback?.stop()
    }

    /// The voice knows the Latin alphabet; other scripts come out as letter names.
    static func readable(_ text: String) -> Bool {
        let letters = text.unicodeScalars.filter { $0.properties.isAlphabetic }
        let latin = letters.filter { $0.value < 0x250 || (0x1E00...0x1EFF).contains($0.value) }
        return latin.count * 2 >= letters.count
    }

    // MARK: The helper

    private func launch(_ i: Install) {
        let p = Process(), stdin = Pipe(), stdout = Pipe()
        p.executableURL = URL(fileURLWithPath: i.python)
        p.arguments = ["-I", i.script, i.model]
        p.environment = ["PATH": "/usr/bin:/bin"]  // never the app's keys
        p.standardInput = stdin
        p.standardOutput = stdout
        p.standardError = FileHandle.nullDevice
        _ = fcntl(stdin.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        do { try p.run() } catch {
            failed = true
            return
        }
        process = p
        input = stdin.fileHandleForWriting
        let out = stdout.fileHandleForReading
        Thread.detachNewThread { [weak self] in
            while let head = Self.read(8, from: out), let body = Self.read(Self.uint32(head, 4), from: out) {
                guard let self else { return }
                self.received(Self.uint32(head, 0), body)
            }
            self?.helperEnded()
        }
    }

    private static func uint32(_ d: Data, _ at: Int) -> Int {
        (0..<4).reduce(0) { $0 | Int(d[d.startIndex + at + $1]) << (8 * $1) }
    }

    /// Exactly `count` bytes, or nil at the end.
    private static func read(_ count: Int, from h: FileHandle) -> Data? {
        var d = Data()
        while d.count < count {
            guard let more = try? h.read(upToCount: count - d.count), !more.isEmpty else { return nil }
            d.append(more)
        }
        return d
    }

    private func received(_ id: Int, _ pcm: Data) {
        guard id > 0 else { return }  // loaded
        if pcm.isEmpty {
            // After its sound was handed over, so it never looks finished in between.
            player.async { [weak self] in
                guard let self else { return }
                self.lock.withLock { self.pending.removeAll { $0.id == UInt32(id) } }
            }
            return
        }
        player.async { [weak self] in
            guard let self else { return }
            let wanted = self.lock.withLock {
                guard id >= Int(self.firstWanted) else { return false }
                let now = self.clock()
                self.playsUntil = max(now, self.playsUntil) + Double(pcm.count / 2) / Self.sampleRate
                return true
            }
            if wanted { self.sink.play(pcm) }
        }
    }

    /// It could not start or crashed: the Mac's own voice says what is left.
    private func helperEnded() {
        player.async { [weak self] in
            guard let self else { return }
            let left = self.lock.withLock {
                self.failed = true
                defer { self.pending.removeAll() }
                return self.pending.map(\.text)
            }
            for t in left { self.fallback?.speak(t) }
        }
    }
}
