import SwiftUI

@main
struct FRPVoiceMicApp: App {
    @StateObject private var controller = MicStreamController()

    var body: some Scene {
        WindowGroup {
            ContentView(controller: controller)
        }
    }
}
