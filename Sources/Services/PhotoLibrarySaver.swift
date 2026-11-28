import Foundation
import Photos

enum PhotoLibrarySaver {
    enum Outcome {
        case success
        case denied
        case failed(String)
    }

    /// Copies an image or video file into the Photo Library (add-only permission).
    /// The completion handler runs on the main thread.
    static func save(_ file: ReceivedFile, completion: @escaping (Outcome) -> Void) {
        let url = file.url
        let isVideo = file.isVideo
        PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
            guard status == .authorized || status == .limited else {
                DispatchQueue.main.async { completion(.denied) }
                return
            }
            PHPhotoLibrary.shared().performChanges({
                let request = PHAssetCreationRequest.forAsset()
                let options = PHAssetResourceCreationOptions()
                options.originalFilename = url.lastPathComponent
                request.addResource(with: isVideo ? .video : .photo, fileURL: url, options: options)
            }, completionHandler: { success, error in
                DispatchQueue.main.async {
                    if success {
                        completion(.success)
                    } else {
                        completion(.failed(error?.localizedDescription ?? ""))
                    }
                }
            })
        }
    }
}
