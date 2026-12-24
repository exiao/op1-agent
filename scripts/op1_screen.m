#import <Vision/Vision.h>
#import <CoreML/CoreML.h>
#import <ImageIO/ImageIO.h>

static NSArray *pixels(CGRect r) {
    return @[@(r.origin.x), @(r.origin.y), @(r.size.width), @(r.size.height)];
}

// Measure the fraction of bright pixels in text boxes for reversed menu labels.
// No pixels are returned unless an explicit camera crop is requested.
static double light(CGImageRef image, CGRect box) {
    CGImageRef row=CGImageCreateWithImageInRect(image,box);
    if (!row) return -1;
    unsigned char buffer[64*24]={0};
    CGColorSpaceRef gray = CGColorSpaceCreateDeviceGray();
    CGContextRef ctx=CGBitmapContextCreate(buffer,64,24,8,64,gray,kCGImageAlphaNone);
    CGColorSpaceRelease(gray);
    if (!ctx) { CGImageRelease(row); return -1; }
    CGContextDrawImage(ctx,CGRectMake(0,0,64,24),row);
    CGImageRelease(row);
    CGContextRelease(ctx);
    int n=0;
    for (int i=0;i<64*24;i++) n+=buffer[i]>=116;
    return (double)n/(64*24);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        // One bounded still on stdin. Never load URLs or interpret source filenames.
        NSUInteger limit = 16 * 1024 * 1024;
        NSData *data = [NSFileHandle.fileHandleWithStandardInput readDataOfLength:limit + 1];
        if (data.length > limit) return 2;
        CGImageSourceRef source = CGImageSourceCreateWithData((__bridge CFDataRef)data, NULL);
        if (!source) return 2;
        NSString *type = (__bridge NSString *)CGImageSourceGetType(source);
        if (![@[@"public.jpeg", @"public.png", @"public.heic"] containsObject:type]) return 2;
        NSDictionary *info = CFBridgingRelease(CGImageSourceCopyPropertiesAtIndex(source, 0, NULL));
        NSInteger w = [info[(__bridge NSString *)kCGImagePropertyPixelWidth] integerValue];
        NSInteger h = [info[(__bridge NSString *)kCGImagePropertyPixelHeight] integerValue];
        if (w < 1 || h < 1 || w > 10000 || h > 10000 || w * h > 24000000) return 2;

        // Apply EXIF orientation at original resolution before cropping.
        NSDictionary *options = @{
            (__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways: @YES,
            (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform: @YES,
            (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize: @(MAX(w, h))
        };
        CGImageRef image = CGImageSourceCreateThumbnailAtIndex(source, 0, (__bridge CFDictionaryRef)options);
        if (!image || CGImageSourceGetStatusAtIndex(source, 0) != kCGImageStatusComplete) return 2;
        CFRelease(source);
        CGRect full = CGRectMake(0, 0, CGImageGetWidth(image), CGImageGetHeight(image));
        CGRect area = full;
        BOOL save = argc == 6 && !strcmp(argv[5], "--jpeg");
        if (argc == 5 || save) {
            area = CGRectMake(atoi(argv[1]), atoi(argv[2]), atoi(argv[3]), atoi(argv[4]));
            if (!CGRectContainsRect(full, area) || CGRectIsEmpty(area)) return 3;
        }
        CGImageRef region = CGImageCreateWithImageInRect(image, area);
        CGImageRelease(image);
        if (!region) return 2;
        VNRecognizeTextRequest *request = [VNRecognizeTextRequest new];
        // Avoid accelerator model initialization failures in command-line processes.
        if (@available(macOS 14.0, *)) {
            NSDictionary *devices = [request supportedComputeStageDevicesAndReturnError:NULL];
            for (VNComputeStage stage in devices) {
                for (id device in devices[stage]) {
                    if ([device isKindOfClass:MLCPUComputeDevice.class])
                        [request setComputeDevice:device forComputeStage:stage];
                }
            }
        }
        request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        request.recognitionLanguages = @[@"en-US"];
        request.usesLanguageCorrection = NO;
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:region options:@{}];
        // Encode only the requested region, without metadata from the source.
        NSMutableData *jpeg = nil;
        if (save) {
            jpeg = [NSMutableData data];
            CGImageDestinationRef dst = CGImageDestinationCreateWithData(
                (__bridge CFMutableDataRef)jpeg, CFSTR("public.jpeg"), 1, NULL);
            if (!dst) return 4;
            CGImageDestinationAddImage(dst, region, NULL);
            BOOL ok = CGImageDestinationFinalize(dst);
            CFRelease(dst);
            if (!ok || jpeg.length > limit) return 4;
        }
        if (![handler performRequests:@[request] error:NULL]) return 4;

        NSMutableArray *lines = [NSMutableArray array];
        BOOL truncated = NO;
        for (VNRecognizedTextObservation *item in request.results) {
            if (lines.count == 32) { truncated = YES; break; }
            VNRecognizedText *best = [item topCandidates:1].firstObject;
            if (!best) continue;
            // Vision uses a normalized lower-left origin within the crop.
            CGRect box = VNImageRectForNormalizedRect(item.boundingBox, area.size.width, area.size.height);
            box.origin.y = area.size.height - CGRectGetMaxY(box);
            box = CGRectIntersection(area, CGRectIntegral(CGRectOffset(box, area.origin.x, area.origin.y)));
            if (CGRectIsEmpty(box)) continue;
            if (best.string.length > 160) { truncated = YES; continue; }
            [lines addObject:@{@"text": best.string, @"confidence": @(best.confidence),
                               @"bounds": pixels(box), @"bright_fraction": @(light(region,CGRectOffset(box,-area.origin.x,-area.origin.y)))}];
        }
        CGImageRelease(region);
        NSDictionary *result = @{@"image_size": @[@(full.size.width), @(full.size.height)],
                                 @"crop": pixels(area), @"lines": lines, @"truncated": @(truncated)};
        NSData *json = [NSJSONSerialization dataWithJSONObject:result options:0 error:NULL];
        if (!json) return 4;
        NSFileHandle *out = NSFileHandle.fileHandleWithStandardOutput;
        [out writeData:json];
        if (save) {
            [out writeData:[NSData dataWithBytes:"\n" length:1]];
            [out writeData:jpeg];
        }
    }
}
