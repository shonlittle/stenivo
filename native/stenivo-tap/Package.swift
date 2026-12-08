// swift-tools-version:5.10
// stenivo-tap: captures this Mac's system audio with a Core Audio process tap
// and streams it to Stenivo (PLAN M10, decisions D14–D16).
import PackageDescription

let package = Package(
    name: "stenivo-tap",
    platforms: [.macOS("14.4")],
    targets: [
        .executableTarget(
            name: "stenivo-tap",
            path: "Sources/stenivo-tap",
            linkerSettings: [
                .linkedFramework("CoreAudio"),
                .linkedFramework("AudioToolbox"),
                .linkedFramework("AVFoundation"),
            ]
        )
    ]
)
