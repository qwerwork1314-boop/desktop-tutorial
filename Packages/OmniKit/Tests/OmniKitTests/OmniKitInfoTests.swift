import Testing
@testable import OmniKit

@Test func versionIsSemantic() {
    #expect(OmniKitInfo.version.split(separator: ".").count == 3)
}
