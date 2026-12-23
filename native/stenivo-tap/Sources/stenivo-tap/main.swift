// stenivo-tap: streams this Mac's system audio to Stenivo without BlackHole.
//
// A global Core Audio process tap (macOS 14.4+) mixes everything the Mac
// plays, except the excluded processes (Stenivo itself), into a private
// aggregate device clocked by the current output device. The audio is
// converted to 16 kHz mono float32 and written raw to stdout. Status goes to
// stderr as one JSON object per line:
//   {"event":"ready","device":"…","rate":48000,"channels":2}
//   {"event":"device_changed","device":"…"}
//   {"event":"silent_while_playing"}   exact silence while another app plays:
//                                      the permission is most likely off
//   {"event":"hearing"}                sound again after that
//   {"event":"error","code":"…","message":"…"}
//   with --app only (M23):
//   {"event":"app_silent_while_playing"}  15 s without the app, another app plays
//   {"event":"app_gone"}                  the app has not been running for 15 s
//   {"event":"app_heard"}                 it plays again after either of those
//   {"event":"recording_everything"}      after the command below
// The helper exits when stdin closes, so it never outlives Stenivo. One command
// is read from stdin, a line saying "record_everything": it widens a one-app tap
// to the whole Mac without a gap.
// It logs no audio and no content, only device names and formats.
//
//   stenivo-tap [--exclude-pid PID]…   stream (default excludes the parent)
//     --app BUNDLE_ID                  only this app and its helper processes
//   stenivo-tap --list-apps [--exclude-pid PID]…
//                                      print the running apps that use audio
//   stenivo-tap --check                print {"supported":…,"macos":"…"}

import AVFoundation
import AppKit
import AudioToolbox
import CoreAudio
import Foundation
import TapCore

let outputRate = 16_000.0

// MARK: - stderr status lines

func emit(_ fields: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys]) else {
        return
    }
    FileHandle.standardError.write(data + Data([0x0A]))
}

struct TapError: Error {
    let code: String
    let message: String
    init(_ code: String, _ message: String) {
        self.code = code
        self.message = message
    }
    init(_ code: String, _ what: String, _ status: OSStatus) {
        self.init(code, "\(what) failed (OSStatus \(status))")
    }
}

func fail(_ error: TapError) -> Never {
    emit(["event": "error", "code": error.code, "message": error.message])
    exit(1)
}

// MARK: - Core Audio property helpers

func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
}

func readValue<T: BitwiseCopyable>(
    _ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ initial: T
) throws -> T {
    var addr = address(selector)
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let status = withUnsafeMutableBytes(of: &value) { bytes in
        AudioObjectGetPropertyData(object, &addr, 0, nil, &size, bytes.baseAddress!)
    }
    guard status == noErr else { throw TapError("core_audio", "Reading property \(selector)", status) }
    return value
}

func readString(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) throws -> String {
    var addr = address(selector)
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    guard status == noErr, let value else { throw TapError("core_audio", "Reading property \(selector)", status) }
    return value.takeRetainedValue() as String
}

/// The audio-server object for a process, or nil if it has never used audio.
func processObject(pid: pid_t) -> AudioObjectID? {
    var addr = address(kAudioHardwarePropertyTranslatePIDToProcessObject)
    var pid = pid
    var object = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    let status = AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject), &addr,
        UInt32(MemoryLayout<pid_t>.size), &pid, &size, &object
    )
    return status == noErr && object != kAudioObjectUnknown ? object : nil
}

func defaultOutputDevice() throws -> (id: AudioObjectID, uid: String, name: String) {
    let id = try readValue(
        AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice,
        AudioObjectID(kAudioObjectUnknown)
    )
    guard id != kAudioObjectUnknown else { throw TapError("no_output_device", "This Mac has no output device") }
    return (id, try readString(id, kAudioDevicePropertyDeviceUID), try readString(id, kAudioObjectPropertyName))
}

/// Every process the audio server knows, playing or not.
func audioProcesses() -> [AudioObjectID] {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var addr = address(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var objects = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &objects) == noErr else { return [] }
    return Array(objects.prefix(Int(size) / MemoryLayout<AudioObjectID>.size))
}

func isOn(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> Bool {
    ((try? readValue(object, selector, UInt32(0))) ?? 0) != 0
}

func bundleID(_ object: AudioObjectID) -> String {
    (try? readString(object, kAudioProcessPropertyBundleID)) ?? ""
}

/// Whether any process other than the excluded ones is playing audio now.
func othersArePlaying(excluding excluded: Set<AudioObjectID>) -> Bool {
    audioProcesses().contains { !excluded.contains($0) && isOn($0, kAudioProcessPropertyIsRunningOutput) }
}

// MARK: - Apps (M23)

/// The running apps that use audio, those using the microphone first.
func listApps(excluding excluded: Set<AudioObjectID>) -> [[String: Any]] {
    var names: [String: String] = [:]
    for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular {
        if let id = app.bundleIdentifier, canBeSeparated(id) { names[id] = app.localizedName ?? id }
    }
    var found: [String: (microphone: Bool, playing: Bool)] = [:]
    var own: Set<String> = []
    for object in audioProcesses() {
        guard let app = owner(of: bundleID(object), among: Array(names.keys)) else { continue }
        if excluded.contains(object) { own.insert(app) }
        let old = found[app] ?? (false, false)
        found[app] = (
            old.microphone || isOn(object, kAudioProcessPropertyIsRunningInput),
            old.playing || isOn(object, kAudioProcessPropertyIsRunningOutput)
        )
    }
    func rank(_ app: String) -> (Int, Int, String) {
        (found[app]!.microphone ? 0 : 1, found[app]!.playing ? 0 : 1, names[app]!.lowercased())
    }
    return found.keys.filter { !own.contains($0) }.sorted { rank($0) < rank($1) }.map {
        [
            "bundle_id": $0, "name": names[$0]!, "uses_microphone": found[$0]!.microphone,
            "playing": found[$0]!.playing,
        ]
    }
}

// MARK: - stdout

func writeAll(_ pointer: UnsafeRawPointer, _ count: Int) {
    var offset = 0
    while offset < count {
        let written = write(STDOUT_FILENO, pointer + offset, count - offset)
        if written < 0 {
            if errno == EINTR { continue }
            exit(0)  // Stenivo closed the pipe
        }
        offset += written
    }
}

// MARK: - The tap

final class SystemTap {
    private let excluded: [AudioObjectID]
    /// Record only this app; nil records everything. Touched on `control` after start.
    private var app: String?
    private var description = CATapDescription()
    private var watch = AppWatch(limit: 15)
    private let control = DispatchQueue(label: "stenivo.tap.control")
    private let io = DispatchQueue(label: "stenivo.tap.io", qos: .userInteractive)
    private let outFormat = AVAudioFormat(
        commonFormat: .pcmFormatFloat32, sampleRate: outputRate, channels: 1, interleaved: false
    )!
    private var tapID = AudioObjectID(kAudioObjectUnknown)
    private var aggregateID = AudioObjectID(kAudioObjectUnknown)
    private var procID: AudioDeviceIOProcID?
    private var outputUID = ""
    // Refusal detection: macOS sends exact zeros when the permission is off.
    private let heardLock = NSLock()
    private var heardSound = false
    private var silentSeconds = 0
    private var reportedSilence = false
    private var watchdog: DispatchSourceTimer?

    init(excluding pids: [pid_t], app: String?) {
        excluded = pids.compactMap(processObject(pid:))
        self.app = app
    }

    /// The chosen app's processes; Stenivo's own never count.
    private func processes(of app: String) -> [AudioObjectID] {
        audioProcesses().filter { !excluded.contains($0) && belongs(bundleID($0), to: app) }
    }

    /// Hands the changed description to the running tap; the stream has no gap.
    private func applyDescription() {
        var addr = address(kAudioTapPropertyDescription)
        var value = description
        let status = withUnsafeMutablePointer(to: &value) {
            AudioObjectSetPropertyData(tapID, &addr, 0, nil, UInt32(MemoryLayout<CATapDescription>.size), $0)
        }
        // Without the recording permission this is refused; the silence check reports that.
        if status != noErr && status != kAudioDevicePermissionsError {
            fail(TapError("tap_failed", "Changing what is recorded", status))
        }
    }

    /// The app's helpers come and go during a call: follow them.
    private func followApp() {
        guard let app else { return }
        let now = processes(of: app)
        if Set(now) == Set(description.processes) { return }
        description.processes = now
        applyDescription()
    }

    func recordEverything() {
        control.async {
            guard self.app != nil else { return }
            self.app = nil
            self.description.processes = self.excluded
            self.description.isExclusive = true
            self.applyDescription()
            self.silentSeconds = 0
            emit(["event": "recording_everything"])
        }
    }

    private func checkApp() {
        guard let app else { return }
        followApp()
        let own = processes(of: app)
        let event = watch.tick(
            running: !own.isEmpty,
            playing: own.contains { isOn($0, kAudioProcessPropertyIsRunningOutput) },
            othersPlaying: othersArePlaying(excluding: Set(excluded + own))
        )
        switch event {
        case .silentWhilePlaying: emit(["event": "app_silent_while_playing"])
        case .gone: emit(["event": "app_gone"])
        case .heard: emit(["event": "app_heard"])
        case nil: break
        }
    }

    /// Whether something this tap should hear is playing.
    private func soundExpected() -> Bool {
        guard let app else { return othersArePlaying(excluding: Set(excluded)) }
        return processes(of: app).contains { isOn($0, kAudioProcessPropertyIsRunningOutput) }
    }

    private func markHeard() {
        heardLock.lock()
        heardSound = true
        heardLock.unlock()
    }

    /// Once a second: exact silence for 3 s while a recorded app plays sound means
    /// the permission is (most likely) off. Runs on the control queue.
    private func checkSilence() {
        heardLock.lock()
        let heard = heardSound
        heardSound = false
        heardLock.unlock()
        if heard {
            silentSeconds = 0
            if reportedSilence {
                reportedSilence = false
                emit(["event": "hearing"])
            }
        } else if soundExpected() {
            silentSeconds += 1
            if silentSeconds >= 3 && !reportedSilence {
                reportedSilence = true
                emit(["event": "silent_while_playing"])
            }
        } else {
            silentSeconds = 0
        }
    }

    func start() throws {
        description = app.map { CATapDescription(stereoMixdownOfProcesses: processes(of: $0)) }
            ?? CATapDescription(stereoGlobalTapButExcludeProcesses: excluded)
        description.name = "Stenivo system audio"
        description.isPrivate = true
        description.muteBehavior = .unmuted
        var tap = AudioObjectID(kAudioObjectUnknown)
        let status = AudioHardwareCreateProcessTap(description, &tap)
        guard status == noErr else { throw TapError("tap_failed", "Creating the system audio tap", status) }
        tapID = tap
        let uid = description.uuid.uuidString
        try control.sync { try self.connect(tapUID: uid, announce: "ready") }

        let timer = DispatchSource.makeTimerSource(queue: control)
        timer.schedule(deadline: .now() + 1, repeating: 1)
        timer.setEventHandler { [weak self] in
            self?.checkApp()
            self?.checkSilence()
        }
        timer.resume()
        watchdog = timer

        if app != nil {
            var list = address(kAudioHardwarePropertyProcessObjectList)
            AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &list, control) { _, _ in
                self.followApp()
            }
        }

        var addr = address(kAudioHardwarePropertyDefaultOutputDevice)
        AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, control) { _, _ in
            do {
                try self.connect(tapUID: uid, announce: "device_changed")
            } catch let error as TapError {
                fail(error)
            } catch {
                fail(TapError("core_audio", "\(error)"))
            }
        }
    }

    /// (Re)builds the aggregate device on the current output device and starts IO.
    private func connect(tapUID: String, announce event: String) throws {
        let output = try defaultOutputDevice()
        if output.uid == outputUID && aggregateID != kAudioObjectUnknown { return }
        disconnect()
        outputUID = output.uid

        let config: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Stenivo system audio",
            kAudioAggregateDeviceUIDKey: "com.stenivo.tap." + UUID().uuidString,
            kAudioAggregateDeviceMainSubDeviceKey: output.uid,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            // Waiting for the tap's first sound would leave a one-app recording without
            // any audio until the app plays, which looks like a lost device.
            kAudioAggregateDeviceTapAutoStartKey: app == nil,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: output.uid]],
            kAudioAggregateDeviceTapListKey: [
                [kAudioSubTapDriftCompensationKey: true, kAudioSubTapUIDKey: tapUID]
            ],
        ]
        var aggregate = AudioObjectID(kAudioObjectUnknown)
        var status = AudioHardwareCreateAggregateDevice(config as CFDictionary, &aggregate)
        guard status == noErr else { throw TapError("aggregate_failed", "Creating the capture device", status) }
        aggregateID = aggregate

        var asbd = try readValue(tapID, kAudioTapPropertyFormat, AudioStreamBasicDescription())
        guard let inFormat = AVAudioFormat(streamDescription: &asbd),
              let converter = AVAudioConverter(from: inFormat, to: outFormat)
        else { throw TapError("format", "Unsupported tap format \(asbd.mSampleRate) Hz") }
        converter.downmix = true
        let outFormat = self.outFormat
        let ratio = outputRate / inFormat.sampleRate
        let markHeard = { [weak self] in self?.markHeard() }

        func convertAndWrite(_ input: UnsafePointer<AudioBufferList>) {
            guard let buffer = AVAudioPCMBuffer(pcmFormat: inFormat, bufferListNoCopy: input, deallocator: nil),
                  buffer.frameLength > 0
            else { return }
            let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 32
            guard let out = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: capacity) else { return }
            var given = false
            var error: NSError?
            converter.convert(to: out, error: &error) { _, inputStatus in
                if given {
                    inputStatus.pointee = .noDataNow
                    return nil
                }
                given = true
                inputStatus.pointee = .haveData
                return buffer
            }
            if out.frameLength > 0, let samples = out.floatChannelData?[0] {
                let frames = UnsafeBufferPointer(start: samples, count: Int(out.frameLength))
                if frames.contains(where: { $0 != 0 }) { markHeard() }
                writeAll(samples, Int(out.frameLength) * MemoryLayout<Float>.size)
            }
        }
        var proc: AudioDeviceIOProcID?
        status = AudioDeviceCreateIOProcIDWithBlock(&proc, aggregate, io) { _, input, _, _, _ in
            autoreleasepool { convertAndWrite(input) }
        }
        guard status == noErr, let proc else { throw TapError("io_failed", "Starting capture", status) }
        procID = proc
        status = AudioDeviceStart(aggregate, proc)
        guard status == noErr else { throw TapError("io_failed", "Starting capture", status) }
        emit([
            "event": event, "device": output.name, "rate": inFormat.sampleRate,
            "channels": Int(inFormat.channelCount),
        ])
    }

    private func disconnect() {
        if let procID {
            AudioDeviceStop(aggregateID, procID)
            AudioDeviceDestroyIOProcID(aggregateID, procID)
        }
        procID = nil
        if aggregateID != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(aggregateID) }
        aggregateID = AudioObjectID(kAudioObjectUnknown)
        outputUID = ""
    }

    func stop() {
        control.sync {
            watchdog?.cancel()
            disconnect()
        }
        if tapID != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tapID) }
        tapID = AudioObjectID(kAudioObjectUnknown)
    }
}

// MARK: - main

let args = Array(CommandLine.arguments.dropFirst())
if args.contains("--check") {
    let version = ProcessInfo.processInfo.operatingSystemVersion
    let supported = ProcessInfo.processInfo.isOperatingSystemAtLeast(
        OperatingSystemVersion(majorVersion: 14, minorVersion: 4, patchVersion: 0)
    )
    let text = "{\"macos\":\"\(version.majorVersion).\(version.minorVersion).\(version.patchVersion)\",\"supported\":\(supported)}\n"
    FileHandle.standardOutput.write(text.data(using: .utf8)!)
    exit(0)
}

var excludedPIDs: [pid_t] = []
var chosenApp: String?
var listing = false
var index = 0
while index < args.count {
    if args[index] == "--exclude-pid", index + 1 < args.count, let pid = pid_t(args[index + 1]) {
        excludedPIDs.append(pid)
        index += 2
    } else if args[index] == "--app", index + 1 < args.count, !args[index + 1].isEmpty {
        chosenApp = args[index + 1]
        index += 2
    } else if args[index] == "--list-apps" {
        listing = true
        index += 1
    } else {
        fail(TapError("usage", "Unknown argument \(args[index])"))
    }
}
if excludedPIDs.isEmpty { excludedPIDs = [getppid()] }
if listing {
    let apps = listApps(excluding: Set(excludedPIDs.compactMap(processObject(pid:))))
    let data = try JSONSerialization.data(withJSONObject: ["apps": apps], options: [.sortedKeys])
    FileHandle.standardOutput.write(data + Data([0x0A]))
    exit(0)
}

signal(SIGPIPE, SIG_IGN)
let tap = SystemTap(excluding: excludedPIDs, app: chosenApp)
do {
    try tap.start()
} catch let error as TapError {
    fail(error)
}

// Commands from Stenivo; exit when it closes our stdin (or dies).
Thread.detachNewThread {
    while let line = readLine() {
        if line == "record_everything" { tap.recordEverything() }
    }
    tap.stop()
    exit(0)
}
var signalSources: [DispatchSourceSignal] = []
for sig in [SIGTERM, SIGINT] {
    signal(sig, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    source.setEventHandler {
        tap.stop()
        exit(0)
    }
    source.resume()
    signalSources.append(source)
}
dispatchMain()
