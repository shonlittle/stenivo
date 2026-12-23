import XCTest

@testable import TapCore

final class AppMatchTests: XCTestCase {
    func testAppAndItsHelpersBelongTogether() {
        XCTAssertTrue(belongs("com.google.Chrome", to: "com.google.Chrome"))
        XCTAssertTrue(belongs("com.google.Chrome.helper", to: "com.google.Chrome"))
        XCTAssertFalse(belongs("com.google.ChromeX", to: "com.google.Chrome"))
        XCTAssertFalse(belongs("com.google", to: "com.google.Chrome"))
        XCTAssertFalse(belongs("", to: ""))
        XCTAssertFalse(belongs(".helper", to: ""))
    }

    func testOwnerIsTheMostSpecificApp() {
        let apps = ["com.acme.call", "com.acme.call.beta", "org.other"]
        XCTAssertEqual(owner(of: "com.acme.call.beta.helper", among: apps), "com.acme.call.beta")
        XCTAssertEqual(owner(of: "com.acme.call.helper", among: apps), "com.acme.call")
        XCTAssertNil(owner(of: "com.apple.audiomxd", among: apps))
    }

    func testSharedAudioAppsAreLeftOut() {
        XCTAssertFalse(canBeSeparated("com.apple.Safari"))
        XCTAssertFalse(canBeSeparated("com.apple.Safari.WebApp.1234"))
        XCTAssertFalse(canBeSeparated("com.apple.FaceTime"))
        XCTAssertTrue(canBeSeparated("us.zoom.xos"))
    }

    func testWarnsOnceWhenOnlyOthersPlay() {
        var watch = AppWatch(limit: 3)
        let ticks = (0..<5).map { _ in watch.tick(running: true, playing: false, othersPlaying: true) }
        XCTAssertEqual(ticks, [nil, nil, .silentWhilePlaying, nil, nil])
        XCTAssertNil(watch.tick(running: true, playing: false, othersPlaying: false))
        XCTAssertEqual(watch.tick(running: true, playing: true, othersPlaying: true), .heard)
        XCTAssertNil(watch.tick(running: true, playing: true, othersPlaying: true))
    }

    func testShortGapsDoNotWarn() {
        var watch = AppWatch(limit: 3)
        for playing in [false, false, true, false, false, true] {
            XCTAssertNil(watch.tick(running: true, playing: playing, othersPlaying: true))
        }
    }

    func testQuittingIsReportedEvenAfterSilence() {
        var watch = AppWatch(limit: 1)
        XCTAssertEqual(watch.tick(running: true, playing: false, othersPlaying: true), .silentWhilePlaying)
        XCTAssertEqual(watch.tick(running: false, playing: false, othersPlaying: false), .gone)
        XCTAssertNil(watch.tick(running: false, playing: false, othersPlaying: true))
        XCTAssertEqual(watch.tick(running: true, playing: true, othersPlaying: false), .heard)
    }
}
