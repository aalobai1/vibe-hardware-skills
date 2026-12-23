// Native macOS AVFoundation camera helper for Desk Bench.
//   cam list                          -> JSON list of cameras (stable uniqueID + localizedName)
//   cam stream ID WIDTH HEIGHT FPS    -> stdout: 4-byte big-endian length + JPEG, repeated
// Compile: swiftc -O cam.swift -o cam
// The terminal that runs this binary needs macOS Camera permission
// (System Settings -> Privacy & Security -> Camera).
import AVFoundation
import CoreImage
import Foundation

func cameras() -> [AVCaptureDevice] {
    AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external, .builtInWideAngleCamera],
        mediaType: .video,
        position: .unspecified
    ).devices
}

final class Sink: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    let context = CIContext()
    let gap: Double
    var last = Date.distantPast
    let out = FileHandle.standardOutput
    init(fps: Double) { gap = 1.0 / fps - 0.005 }
    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard Date().timeIntervalSince(last) > gap, let pixel = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        last = Date()
        let opts = [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.8]
        guard let data = context.jpegRepresentation(of: CIImage(cvPixelBuffer: pixel), colorSpace: CGColorSpaceCreateDeviceRGB(), options: opts) else { return }
        var n = UInt32(data.count).bigEndian
        var packet = Data(bytes: &n, count: 4)
        packet.append(data)
        do { try out.write(contentsOf: packet) } catch { exit(0) }
    }
}

let args = CommandLine.arguments
if args.count == 2, args[1] == "list" {
    let list = cameras().map { ["id": $0.uniqueID, "name": $0.localizedName] }
    print(String(data: try! JSONSerialization.data(withJSONObject: list), encoding: .utf8)!)
    exit(0)
}
guard args.count == 6, args[1] == "stream", let width = Int32(args[3]), let height = Int32(args[4]), let fps = Double(args[5]) else {
    FileHandle.standardError.write("usage: cam list | cam stream ID WIDTH HEIGHT FPS\n".data(using: .utf8)!)
    exit(2)
}
let all = cameras()
guard let device = all.first(where: { $0.uniqueID == args[2] }) ?? all.first(where: {
    $0.uniqueID.hasSuffix(args[2].count > 8 && args[2].hasPrefix("0x") ? String(args[2].suffix(8)) : args[2]) || $0.localizedName == args[2]
}) else {
    FileHandle.standardError.write("missing camera \(args[2])\n".data(using: .utf8)!)
    exit(3)
}
if AVCaptureDevice.authorizationStatus(for: .video) == .denied {
    FileHandle.standardError.write("camera permission denied\n".data(using: .utf8)!)
    exit(5)
}
let session = AVCaptureSession()
session.beginConfiguration()
do { session.addInput(try AVCaptureDeviceInput(device: device)) } catch {
    FileHandle.standardError.write("open failed \(error)\n".data(using: .utf8)!)
    exit(4)
}
let output = AVCaptureVideoDataOutput()
output.alwaysDiscardsLateVideoFrames = true
let sink = Sink(fps: fps)
output.setSampleBufferDelegate(sink, queue: DispatchQueue(label: "camera"))
session.addOutput(output)

func size(_ f: AVCaptureDevice.Format) -> (Int32, Int32) {
    let d = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
    return (d.width, d.height)
}
let locked = (try? device.lockForConfiguration()) != nil
if locked, let format = device.formats.min(by: { abs(size($0).0 - width) + abs(size($0).1 - height) < abs(size($1).0 - width) + abs(size($1).1 - height) }) {
    device.activeFormat = format
    let rates = format.videoSupportedFrameRateRanges
    if let rate = rates.filter({ $0.maxFrameRate >= fps }).min(by: { $0.maxFrameRate < $1.maxFrameRate }) ?? rates.max(by: { $0.maxFrameRate < $1.maxFrameRate }) {
        let want = CMTime(seconds: 1.0 / fps, preferredTimescale: 600)
        let duration = CMTimeMaximum(rate.minFrameDuration, CMTimeMinimum(want, rate.maxFrameDuration))
        device.activeVideoMinFrameDuration = duration
        device.activeVideoMaxFrameDuration = duration
    }
}
session.commitConfiguration()
session.startRunning()
if locked { device.unlockForConfiguration() }
FileHandle.standardError.write("open \(device.localizedName) \(size(device.activeFormat))\n".data(using: .utf8)!)
RunLoop.main.run()
