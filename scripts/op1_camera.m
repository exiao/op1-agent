#import <AVFoundation/AVFoundation.h>
#import <IOKit/audio/IOAudioTypes.h>

@interface Still : NSObject <AVCapturePhotoCaptureDelegate>
@property(nonatomic, strong) dispatch_semaphore_t done;
@property(nonatomic, strong) NSData *jpeg;
@end

@implementation Still
- (void)captureOutput:(AVCapturePhotoOutput *)output
        didFinishProcessingPhoto:(AVCapturePhoto *)photo error:(NSError *)error {
    if (!error) self.jpeg = photo.fileDataRepresentation;
}
- (void)captureOutput:(AVCapturePhotoOutput *)output
        didFinishCaptureForResolvedSettings:(AVCaptureResolvedPhotoSettings *)settings
        error:(NSError *)error {
    if (error) self.jpeg = nil;
    dispatch_semaphore_signal(self.done);
}
@end

static BOOL authorized(void) {
    AVAuthorizationStatus status = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeVideo];
    if (status != AVAuthorizationStatusNotDetermined) return status == AVAuthorizationStatusAuthorized;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block BOOL allowed = NO;
    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeVideo completionHandler:^(BOOL granted) {
        allowed = granted;
        dispatch_semaphore_signal(done);
    }];
    return dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 30 * NSEC_PER_SEC)) == 0
        && allowed;
}

static int capture(AVCaptureDevice *device) {
    if (!authorized()) return 6;
    AVCaptureDeviceInput *input = [AVCaptureDeviceInput deviceInputWithDevice:device error:NULL];
    AVCaptureSession *session = [AVCaptureSession new];
    AVCapturePhotoOutput *output = [AVCapturePhotoOutput new];
    if (!input || ![session canAddInput:input]) return 7;
    [session addInput:input];
    if (![session canAddOutput:output]) return 7;
    [session addOutput:output];
    if (![output.availablePhotoCodecTypes containsObject:AVVideoCodecTypeJPEG]) return 7;
    AVCapturePhotoSettings *settings = [AVCapturePhotoSettings photoSettingsWithFormat:
                                        @{AVVideoCodecKey: AVVideoCodecTypeJPEG}];
    Still *still = [Still new];
    still.done = dispatch_semaphore_create(0);
    [session startRunning];
    if (!session.running) return 7;
    [output capturePhotoWithSettings:settings delegate:still];
    long timeout = dispatch_semaphore_wait(still.done, dispatch_time(DISPATCH_TIME_NOW, 6 * NSEC_PER_SEC));
    [session stopRunning];
    if (timeout || !still.jpeg.length || still.jpeg.length > 16 * 1024 * 1024) return 7;
    [NSFileHandle.fileHandleWithStandardOutput writeData:still.jpeg];
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 1 && (argc != 3 || strcmp(argv[1], "--capture"))) return 5;
        NSString *target = argc == 3 ? [NSString stringWithUTF8String:argv[2]] : nil;
        if (argc == 3 && !target.length) return 5;
        NSArray *types = @[AVCaptureDeviceTypeBuiltInWideAngleCamera, AVCaptureDeviceTypeExternal];
        AVCaptureDeviceDiscoverySession *discovery = [AVCaptureDeviceDiscoverySession
            discoverySessionWithDeviceTypes:types mediaType:AVMediaTypeVideo
            position:AVCaptureDevicePositionUnspecified];
        NSMutableArray *names = [NSMutableArray array];
        AVCaptureDevice *match = nil;
        for (AVCaptureDevice *device in discovery.devices) {
            if (!device.connected || device.isContinuityCamera ||
                [device hasMediaType:AVMediaTypeAudio] || [device hasMediaType:AVMediaTypeMuxed]) continue;
            if (![device.deviceType isEqual:AVCaptureDeviceTypeBuiltInWideAngleCamera] &&
                !([device.deviceType isEqual:AVCaptureDeviceTypeExternal] &&
                  device.transportType == kIOAudioDeviceTransportTypeUSB)) continue;
            NSString *name = device.localizedName;
            if (!name.length) continue;
            [names addObject:name];
            if (target && [name compare:target options:NSLiteralSearch] == NSOrderedSame) {
                if (match) return 5;
                match = device;
            }
        }
        if (target) return match ? capture(match) : 5;
        NSData *json = [NSJSONSerialization dataWithJSONObject:names options:0 error:NULL];
        if (!json) return 7;
        [NSFileHandle.fileHandleWithStandardOutput writeData:json];
    }
}
