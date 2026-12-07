import SwiftUI
import WidgetKit

@main
struct OmniWidgetsBundle: WidgetBundle {
    var body: some Widget {
        OmniLiveActivityWidget()
        OmniAlarmLiveActivity()
        OmniStartControl()
        OmniStopControl()
    }
}
