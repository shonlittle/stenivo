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
// The helper exits when stdin closes, so it never outlives Stenivo.
// It logs no audio and no content, only device names and formats.
//
//   stenivo-tap [--exclude-pid PID]…   stream (default excludes the parent)
//   stenivo-tap --check                print {"supported":…,"macos":"…"}

import AVFoundation
import AudioToolbox
import CoreAudio
import Foundation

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

/// Whether any process other than the excluded ones is playing audio now.
func othersArePlaying(excluding excluded: Set<AudioObjectID>) -> Bool {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var addr = address(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size) == noErr, size > 0 else { return false }
    var objects = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &objects) == noErr else { return false }
    return objects.contains { object in
        !excluded.contains(object)
            && ((try? readValue(object, kAudioProcessPropertyIsRunningOutput, UInt32(0))) ?? 0) != 0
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

    init(excluding pids: [pid_t]) {
        excluded = pids.compactMap(processObject(pid:))
    }

    private func markHeard() {
        heardLock.lock()
        heardSound = true
        heardLock.unlock()
    }

    /// Once a second: exact silence for 3 s while another app plays sound means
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
        } else if othersArePlaying(excluding: Set(excluded)) {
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
        let description = CATapDescription(stereoGlobalTapButExcludeProcesses: excluded)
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
        timer.setEventHandler { [weak self] in self?.checkSilence() }
        timer.resume()
        watchdog = timer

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
            kAudioAggregateDeviceTapAutoStartKey: true,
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
var index = 0
while index < args.count {
    if args[index] == "--exclude-pid", index + 1 < args.count, let pid = pid_t(args[index + 1]) {
        excludedPIDs.append(pid)
        index += 2
    } else {
        fail(TapError("usage", "Unknown argument \(args[index])"))
    }
}
if excludedPIDs.isEmpty { excludedPIDs = [getppid()] }

signal(SIGPIPE, SIG_IGN)
let tap = SystemTap(excluding: excludedPIDs)
do {
    try tap.start()
} catch let error as TapError {
    fail(error)
}

// Exit when Stenivo closes our stdin (or dies).
Thread.detachNewThread {
    var byte: UInt8 = 0
    while read(STDIN_FILENO, &byte, 1) > 0 {}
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
