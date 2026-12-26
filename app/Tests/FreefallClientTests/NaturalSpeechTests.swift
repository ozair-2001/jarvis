import Foundation
import Testing
@testable import FreefallClient

/// A stand-in helper: answers in the real frames, never makes a sound.
@Suite struct NaturalSpeechTests {
    static let helper = """
    import json, struct, sys, time
    def frame(i, b):
        sys.stdout.buffer.write(struct.pack("<II", i, len(b)) + b); sys.stdout.buffer.flush()
    frame(0, b"")
    for line in sys.stdin:
        r = json.loads(line)
        if r["text"] == "crash": sys.exit(1)
        if r["text"] == "slow": time.sleep(0.5)
        frame(r["id"], bytes([r["id"]]) * 4); frame(r["id"], bytes([r["id"]]) * 2); frame(r["id"], b"")
    """

    func engine(_ sink: FakeSink, _ fallback: FakeSpeech, python: String = "/usr/bin/python3",
                clock: @escaping @Sendable () -> TimeInterval = { 0 }) throws -> NaturalSpeech {
        let script = FileManager.default.temporaryDirectory.appendingPathComponent("natural-\(UUID().uuidString).py")
        try Self.helper.write(to: script, atomically: true, encoding: .utf8)
        return NaturalSpeech(install: .init(python: python, script: script.path, model: "none"), sink: sink, fallback: fallback, clock: clock)
    }

    final class Clock: @unchecked Sendable {
        private let lock = NSLock()
        private var t: TimeInterval = 100
        var now: TimeInterval { get { lock.withLock { t } } set { lock.withLock { t = newValue } } }
    }

    func waitUntil(_ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(10)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    @Test func linesPlayInOrderAndCountAsAudibleUntilTheyEnd() async throws {
        let sink = FakeSink(), fallback = FakeSpeech()
        let time = Clock()
        let v = try engine(sink, fallback, clock: { time.now })
        #expect(v.audible == false)
        v.speak("one")
        #expect(v.preparing, "from the moment it is asked")
        v.speak("  ")
        v.speak("two")
        await waitUntil { sink.chunks.count == 4 }
        #expect(sink.chunks == [Data([1, 1, 1, 1]), Data([1, 1]), Data([2, 2, 2, 2]), Data([2, 2])])
        #expect(v.audible == true && !v.preparing)
        time.now += 0.5
        #expect(v.audible == true, "the echo")
        time.now += 0.5
        await waitUntil { !v.preparing }
        #expect(v.audible == false && !v.preparing && fallback.spoken.isEmpty)
    }

    @Test func stopDropsWhatIsStillComing() async throws {
        let sink = FakeSink()
        let v = try engine(sink, FakeSpeech())
        v.speak("slow")
        v.stop()
        v.speak("next")
        await waitUntil { sink.chunks.count == 2 }
        #expect(sink.chunks == [Data([2, 2, 2, 2]), Data([2, 2])] && sink.flushes == 1)
    }

    @Test func theMacVoiceTakesOverWhenTheHelperFails() async throws {
        let sink = FakeSink(), fallback = FakeSpeech()
        let v = try engine(sink, fallback)
        v.speak("crash")
        await waitUntil { fallback.spoken.count == 1 }
        v.speak("after")
        #expect(fallback.spoken == ["crash", "after"])
        let none = FakeSpeech()
        try engine(sink, none, python: "/nowhere/python").speak("hello")
        #expect(none.spoken == ["hello"])
    }

    @Test func otherScriptsGoToTheMacVoice() throws {
        #expect(NaturalSpeech.readable("YouTube khol diya hai, 100%"))
        #expect(NaturalSpeech.readable("123"))
        #expect(!NaturalSpeech.readable("یوٹیوب کھول دیا"))
        let fallback = FakeSpeech()
        try engine(FakeSink(), fallback).speak("यूट्यूब खोल दिया")
        #expect(fallback.spoken.count == 1)
    }
}
