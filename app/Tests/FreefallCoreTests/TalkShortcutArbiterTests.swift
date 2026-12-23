import Testing
@testable import FreefallCore

/// Talking to a running task: the talk shortcut's own keys never stop it.
@Suite struct TalkShortcutArbiterTests {
    let cmd: UInt64 = 0x0010_0000
    let shift: UInt64 = 0x0002_0000

    func arbiter() -> InputArbiter {
        var a = InputArbiter()
        a.talk = Shortcut("cmd+return")
        return a
    }

    @Test func theTalkKeysAreNotATakeover() {
        var a = arbiter()
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 1, flags: cmd), agentBusy: true) == .ignore)
        #expect(a.observe(ObservedInput(kind: .keyDown, keyCode: 36, time: 1.1), agentBusy: true) == .ignore)
        #expect(a.observe(ObservedInput(kind: .keyUp, keyCode: 36, time: 3), agentBusy: true) == .ignore)
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 3.1, flags: 0), agentBusy: true) == .ignore)
    }

    @Test func otherKeysStillAre() {
        var a = arbiter()
        #expect(a.observe(ObservedInput(kind: .keyDown, keyCode: 36, time: 1), agentBusy: true) == .interrupt)
        _ = a.observe(ObservedInput(kind: .flagsChanged, time: 2, flags: cmd), agentBusy: true)
        #expect(a.observe(ObservedInput(kind: .keyDown, keyCode: 8, time: 2.1), agentBusy: true) == .interrupt)
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 3, flags: cmd | shift), agentBusy: true) == .interrupt)
        var plain = InputArbiter()
        #expect(plain.observe(ObservedInput(kind: .flagsChanged, time: 1, flags: cmd), agentBusy: true) == .interrupt)
    }

    @Test func flagBitsRoundTrip() {
        let s = Shortcut("control+option+shift+cmd+k")!
        #expect(Shortcut.modifiers(fromFlags: s.flagBits) == s.modifiers)
    }
}
