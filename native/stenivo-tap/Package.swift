// swift-tools-version:5.10
// stenivo-tap: captures this Mac's system audio with a Core Audio process tap
// and streams it to Stenivo (PLAN M10, decisions D14–D16; one app: M23, D65–D68).
import PackageDescription

let package = Package(
    name: "stenivo-tap",
    platforms: [.macOS("14.4")],
    targets: [
        .target(name: "TapCore", path: "Sources/TapCore"),
        .executableTarget(
            name: "stenivo-tap",
            dependencies: ["TapCore"],
            path: "Sources/stenivo-tap",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("CoreAudio"),
                .linkedFramework("AudioToolbox"),
                .linkedFramework("AVFoundation"),
            ]
        ),
        .testTarget(name: "TapCoreTests", dependencies: ["TapCore"], path: "Tests/TapCoreTests"),
    ]
)
