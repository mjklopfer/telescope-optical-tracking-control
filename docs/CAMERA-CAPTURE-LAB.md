# Camera Capture Lab

`tools/camera_capture_lab.py` is a standalone video-path test. It deliberately
contains no telescope or motor control. Its purpose is to establish reliable
camera capture, preview, recording, timing, and recovery before that producer
is integrated into optical tracking.

The lab benchmarks camera transport independently. For results with a selected feature, live encoders and browser preview, see the [integrated dashboard trials](evidence/2026-12-01-camera-throughput/README.md).

## Architecture

For a display-only view while the dashboard owns the camera, serve the preview page from the Pi with `python3 -m http.server 8010 --directory tools/camera_capture_view` from the repository root. Open port 8010 in the browser. The page uses the running dashboard's preview on port 8000 and reconnects after an interruption. The standalone capture tests below use port 8010 when the display server is stopped.

### Record from a second computer while tracking

Use the dashboard's `/api/camera/acquisition.pnm?role=active` endpoint. It reads unannotated images from the active camera's acquisition buffer. On the recording computer, this example writes a lossless monochrome video and runs until you press **q** in FFmpeg.

```sh
ffmpeg -f image2pipe -framerate 15 -c:v pgm -i "http://PI_ADDRESS:8000/api/camera/acquisition.pnm?role=active" -c:v ffv1 capture.mkv
```

Set the playback rate to suit the capture. FFmpeg assigns evenly spaced timestamps with this command. Each source image header carries the actual acquisition time, sequence number and skipped-frame count for timing analysis. A slow client can miss frames. Reopen the stream after switching cameras or formats. The standalone lab's Start/Stop controls below record on the Pi.

One producer thread owns the camera and continuously reads frames into a small,
bounded in-memory buffer. Preview reads the newest frame. A separate recorder drains retained frames in sequence into FFmpeg using lossless FFV1 in Matroska. The status fields `recorded_frames`, `recording_skipped` and `recording_error` distinguish delivered frames, buffer overruns and writer failures.

The status endpoint reports requested and achieved FPS, total frames, frame
age, timeouts, errors, buffer occupancy, recording status, and camera control
capabilities.

## Synthetic end-to-end test

```bash
cd ~/telescope-optical-tracking-control
.venv/bin/python tools/camera_capture_lab.py \
  --source synthetic --width 640 --height 480 --fps 20 --port 8010
```

Open `http://<raspberry-pi-address>:8010/`. Use **Start recording** and
**Stop recording** to create an FFV1 Matroska file under
`~/.local/share/telescope-optical-tracking/captures`.

## Direct ZWO SDK test

```bash
cd ~/telescope-optical-tracking-control
PYTHONPATH="$PWD" .venv/bin/python tools/camera_capture_lab.py \
  --source zwo --camera-index 0 \
  --width 640 --height 480 --binning 1 --fps 30 \
  --exposure-us 512 --gain 0 --bandwidth 40 \
  --port 8010
```

## ZWO compatibility preview

The compatibility backend uses Allsky's native `capture_ZWO` recovery loop:

```bash
cd ~/telescope-optical-tracking-control
PYTHONPATH="$PWD" .venv/bin/python tools/camera_capture_lab.py \
  --source zwo-allsky --camera-index 0 \
  --width 640 --height 480 --binning 2 --fps 1 \
  --exposure-us 10000 --gain 50 --port 8010
```

This is an opt-in diagnostic fallback, not the normal implementation. On Configuration A it delivered real frames at only about 0.25 FPS while recovering
repeated USB timeouts/resets. Direct continuous video is already the verified
path on Configuration B and does not require Allsky.

Width must be divisible by 8 and height by 2. ZWO FPS is measured output, not a
camera FPS register: exposure, ROI, binning, bit depth, USB bandwidth, and host
performance determine the achieved rate.

## Verified status on November 29, 2026

- Synthetic source: **passed** at approximately 19.2–19.9 FPS when requested at
  20 FPS on the Raspberry Pi.
- Browser/API path: **passed**.
- Recording path: **passed**; a 26-frame Motion-JPEG AVI was written while the
  producer continued running.
- ASI120MM Mini discovery and control enumeration: **passed**.
- ASI120MM Mini continuous video on Configuration A (Trixie/kernel 6.18):
  **failed**; the isolated worker received zero frames and repeated
  `ZWO_IOError: Timeout` replies.
- The same camera and replacement cable on Configuration B, a Pi 3B+/kernel 5.10 setup:
  **passed direct SDK streaming** at approximately 97 FPS at 320x240, 54 FPS at
  640x480 and 13.5 FPS at 1280x960, with zero timeouts or SDK-dropped frames.
- KStars/Ekos through the isolated INDI CCD server: **exposure mode passed**
  (one 1-second preview and five consecutive 0.1-second previews); **live video
  failed** with the stream ON but both FPS counters remaining zero.

The complete hardware matrix, direct SDK, Allsky, INDI, and KStars/Ekos test
record is maintained in
[ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md](ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md).

On Configuration B, the lab serves advancing 640x480 MJPEG video over the LAN at
about 56 FPS with zero capture timeouts. Its old OpenCV 3.2 MJPEG AVI writer
terminated the service in the historical test. The current FFmpeg writer runs outside the producer. Install `ffmpeg` for recording, or use `--disable-recording` for preview-only operation.

The full port-8000 dashboard now uses this same direct SDK path on Configuration B
and has passed fresh-frame and MJPEG checks at about 24-25 processed FPS. The
lab remains an intentionally separate ad-hoc diagnostic on port 8010. Do not
run both simultaneously: ASICamera2 camera ownership is exclusive, and the
second process will fail to open or stream. The lab is not part of normal app
startup.

## Intended integration

Once physical capture is reliable, move camera ownership into an isolated
process and publish the latest frames through shared memory. The tracking
engine, browser preview, and recorder should remain independent consumers.
An SDK hang can then restart only the camera process without dropping telescope
control.
