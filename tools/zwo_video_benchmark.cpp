#include <ASICamera2.h>

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <vector>

int main(int argc, char **argv)
{
    const double seconds = argc > 1 ? std::atof(argv[1]) : 15.0;
    const int width = argc > 2 ? std::atoi(argv[2]) : 640;
    const int height = argc > 3 ? std::atoi(argv[3]) : 480;
    const int binning = argc > 4 ? std::atoi(argv[4]) : 1;
    const long exposureUs = argc > 5 ? std::atol(argv[5]) : 512;
    const long bandwidth = argc > 6 ? std::atol(argv[6]) : 40;

    if (ASIGetNumOfConnectedCameras() < 1)
    {
        std::cerr << "No ZWO camera found\n";
        return 1;
    }

    ASI_CAMERA_INFO info{};
    if (ASIGetCameraProperty(&info, 0) != ASI_SUCCESS)
    {
        std::cerr << "Unable to read ZWO camera properties\n";
        return 1;
    }

    const int id = info.CameraID;
    if (ASIOpenCamera(id) != ASI_SUCCESS || ASIInitCamera(id) != ASI_SUCCESS)
    {
        std::cerr << "Unable to open or initialize ZWO camera\n";
        return 1;
    }

    auto closeCamera = [&]() { ASICloseCamera(id); };
    // Some ASI SDK releases only apply high-speed mode when the ROI is
    // initialized afterward.  Set transport/readout controls first, then
    // explicitly establish an 8-bit ROI.
    if (ASISetControlValue(id, ASI_BANDWIDTHOVERLOAD, bandwidth, ASI_FALSE) != ASI_SUCCESS ||
        ASISetControlValue(id, ASI_EXPOSURE, exposureUs, ASI_FALSE) != ASI_SUCCESS ||
        ASISetControlValue(id, ASI_GAIN, 0, ASI_FALSE) != ASI_SUCCESS ||
        ASISetROIFormat(id, width, height, binning, ASI_IMG_RAW8) != ASI_SUCCESS)
    {
        std::cerr << "Unable to configure ZWO video capture\n";
        closeCamera();
        return 1;
    }

    std::vector<unsigned char> frame(static_cast<size_t>(width) * height);
    int droppedStart = 0;
    int droppedEnd = 0;
    ASIGetDroppedFrames(id, &droppedStart);
    if (ASIStartVideoCapture(id) != ASI_SUCCESS)
    {
        std::cerr << "Unable to start ZWO video capture\n";
        closeCamera();
        return 1;
    }

    const auto started = std::chrono::steady_clock::now();
    const auto deadline = started + std::chrono::duration<double>(seconds);
    double firstFrameSeconds = -1.0;
    unsigned long frames = 0;
    unsigned long timeouts = 0;
    unsigned long otherErrors = 0;
    while (std::chrono::steady_clock::now() < deadline)
    {
        const ASI_ERROR_CODE result = ASIGetVideoData(id, frame.data(), frame.size(), 250);
        if (result == ASI_SUCCESS)
        {
            ++frames;
            if (firstFrameSeconds < 0)
            {
                firstFrameSeconds = std::chrono::duration<double>(
                    std::chrono::steady_clock::now() - started).count();
            }
        }
        else if (result == ASI_ERROR_TIMEOUT)
        {
            ++timeouts;
        }
        else
        {
            ++otherErrors;
        }
    }
    const double elapsed = std::chrono::duration<double>(
        std::chrono::steady_clock::now() - started).count();
    ASIGetDroppedFrames(id, &droppedEnd);
    ASIStopVideoCapture(id);
    closeCamera();

    const double fps = elapsed > 0 ? frames / elapsed : 0.0;
    std::cout << "{\n"
              << "  \"camera\": \"" << info.Name << "\",\n"
              << "  \"roi\": [" << width << ", " << height << "],\n"
              << "  \"binning\": " << binning << ",\n"
              << "  \"exposure_us\": " << exposureUs << ",\n"
              << "  \"bandwidth\": " << bandwidth << ",\n"
              << "  \"elapsed_seconds\": " << elapsed << ",\n"
              << "  \"frames\": " << frames << ",\n"
              << "  \"fps\": " << fps << ",\n"
              << "  \"first_frame_seconds\": " << firstFrameSeconds << ",\n"
              << "  \"timeouts\": " << timeouts << ",\n"
              << "  \"other_errors\": " << otherErrors << ",\n"
              << "  \"sdk_dropped_frames\": " << (droppedEnd - droppedStart) << ",\n"
              << "  \"minimum_fps\": 8.0,\n"
              << "  \"passed\": " << (fps >= 8.0 && otherErrors == 0 ? "true" : "false") << "\n"
              << "}\n";
    return fps >= 8.0 && otherErrors == 0 ? 0 : 2;
}
