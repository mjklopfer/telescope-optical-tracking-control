# ASI120MM Mini on Raspberry Pi 3B+ capture investigation

Transport investigation through November 29, 2026. The [December 1 integrated benchmarks](evidence/2026-12-01-camera-throughput/README.md) cover the subsequent buffered dashboard with live mount commands.

This is the durable hardware and test record for the ZWO capture problem. It
separates camera enumeration, occasional recovered frames, and genuinely useful
continuous video. A driver seeing the camera is not a video-pass result.

## Executive status

| Area | Current status |
| --- | --- |
| Camera detected and controllable | **Verified working** |
| Individual INDI/KStars CCD exposures | **Verified working** |
| Synthetic capture, preview and recording pipeline | **Verified working** |
| Allsky compatibility/recovery capture | **Works slowly; diagnostic only** |
| Normal ZWO SDK continuous video | **Host-dependent: passes on Configuration B; fails on Configuration A** |
| INDI/KStars live video | **Failed on Configuration A; not yet retested on Configuration B** |
| ZWO source suitable for optical tracking | **Live optical correction demonstrated on Configuration B. Sustained moving-target and repeatable diagonal convergence tests remain open.** |
| CSI/Picamera2 and generic USB/UVC camera support | **Must remain independent and usable** |

The camera and cable are no longer the core blocker. The same ASI120MM Mini and
replacement cable sustain high-rate continuous video on the older Configuration B Pi
3B+ environment, while Configuration A repeatedly times out and resets the USB
device. The unresolved blocker is therefore host-dependent: Pi board, kernel/OS
USB behavior, SDK version, or an interaction among them.

## Tested hardware and operating environments

Two separate Raspberry Pi 3B+ hosts produced different continuous-video
results. Host-specific failures below must not be generalized to the passing
Configuration B configuration.

| Item | Configuration A | Configuration B |
| --- | --- | --- |
| Model | Raspberry Pi 3 Model B Plus Rev 1.4 | Raspberry Pi 3 Model B Plus Rev 1.3 |
| OS | Raspbian GNU/Linux 13 (Trixie) | Raspbian GNU/Linux 10 (Buster) |
| Kernel / Python | `6.18.60+rpt-rpi-v7`, 32-bit `armv7l`; Python 3.13.5 | `5.10.103-v7+`, 32-bit `armv7l`; Python 3.7.3 |
| Camera | ZWO ASI120MM Mini, USB ID `03c3:120c` | Same physical camera |
| Direct SDK result | Repeated timeouts and USB resets | Continuous video passes at all three tested ROIs |
| Full dashboard | ZWO live video not usable | Port 8000 passes at 640x480 and about 24-25 processed FPS |
| USB permission | SDK access installed | Persistent `deploy/99-zwo-asi.rules` required after reboot |
| KStars / INDI | 3.6.2 exposures pass; INDI live video fails | Not required for the passing direct-SDK path |

The USB tree also contains the Pi 3B+'s internal LAN78xx Ethernet device. The
camera is nevertheless on a 480 Mbit/s branch and the test host was using Wi-Fi,
so active Ethernet traffic was not the observed bottleneck.

## Architecture built for repeatable testing

`tools/camera_capture_lab.py` is an isolated camera test application. It has:

- one producer thread that owns the camera;
- a bounded latest-frame buffer so preview and recording cannot gate capture;
- MJPEG browser preview and a JSON status endpoint;
- Motion-JPEG AVI recording;
- synthetic, direct ZWO SDK, and Allsky ZWO compatibility sources; and
- requested/achieved FPS, frame age, timeout, error, and buffer counters.

This deliberately excludes telescope and tracking activity. It proves whether
fresh camera frames exist before the rest of the stack is involved.

## Completed tests and results

| Test | Result | Evidence / interpretation |
| --- | --- | --- |
| Synthetic producer at requested 20 FPS | **PASS** | Approximately 19.2-19.9 FPS on the Pi |
| Browser/API transport | **PASS** | Fresh synthetic frames and status delivered |
| AVI recording without gating producer | **PASS** | 26/26 MJPEG frames decoded after recording |
| ASI camera discovery | **PASS** | ASI120MM Mini enumerated and controls read |
| Direct `python-zwoasi` snapshot | **FAIL** | First capture timed out |
| Direct `python-zwoasi` continuous video | **FAIL** | Zero frames; repeated `ZWO_IOError: Timeout` |
| Direct C/C++ ASI SDK video | **FAIL** | Zero frames |
| Multiple ROI/bin/USB configurations | **FAIL** | Zero frames at 1280x960, 640x480 and 320x240; bin 1/2; RAW8; high-speed on/off; bandwidth 40/45/80/90/95; 10-20 ms exposure |
| Lin_guider-style two-buffer flush before read | **FAIL** | Zero of 20 frames; both zero-timeout flush calls also timed out |
| Allsky native `capture_ZWO` compatibility loop | **PARTIAL** | Real 640x480 images, but only about 0.242-0.245 FPS with repeated USB timeout/reset recovery |
| Allsky-backed AVI | **PARTIAL/PASS** | 8/8 recorded frames decoded; rate is unusable for tracking |
| Physical frame at 1 ms, gain 0 | **PARTIAL** | Min 149, max 255, mean 235.75, standard deviation 29.72; nonuniform real image but still very bright |
| INDI device connection and property enumeration | **PASS** | `ZWO CCD ASI120MM Mini` connected; exposure, gain, bandwidth, high-speed and streaming controls exposed |
| INDI 640x480 RAW8 video stream | **FAIL** | Stream ON, 10 ms, bandwidth 40, high-speed ON; estimated and average FPS remained 0; kernel logged a USB reset |
| KStars launch and camera-only profile creation | **PASS** | KStars is running; isolated profile targets `127.0.0.1:7626` |
| KStars/Ekos single CCD exposure | **PASS** | A 1-second 1280x960 RAW16 preview returned a FITS BLOB and opened in the KStars FITS Viewer; reported download time was 0.29 s |
| KStars/Ekos repeated CCD exposures | **PASS** | Five consecutive 0.1-second previews returned five images; reported download times were 0.19-0.32 s |
| KStars/Ekos live video | **FAIL** | Stream entered ON/BUSY at 0.1-second target exposure, but `EST_FPS=0`, `AVG_FPS=0`, and no video BLOB arrived |
| Direct INDI local-upload exposure loop | **PARTIAL** | Nine files were produced from ten requested 0.05-second RAW8 exposures; all were saturated at the current indoor illumination. The test client's four-second confirmation wait makes this unsuitable as a throughput measurement |
| Conservative Pi 3 streaming settings | **FAIL** | RAW8, 320x240, 10 ms, bandwidth 40, high-speed OFF: no sustained stream, average FPS remained zero, and the kernel logged another `reset high-speed USB device ... using dwc_otg` |
| Reboot plus different Pi USB connection point | **FAIL / no improvement** | Reboot was independently confirmed at 11 minutes uptime. The camera enumerated cleanly as `03c3:120c` at 480 Mbit/s on path `1-1.2`, with no resets before capture. Repeating RAW8 320x240, 10 ms, bandwidth 40, high-speed OFF produced zero frames, 14 SDK timeouts in 10.509 seconds, and six new `dwc_otg` USB resets. |
| Replacement USB data cable after reboot | **FAIL / identical result** | The Pi reboot was independently confirmed and the camera enumerated cleanly at 480 Mbit/s on path `1-1.1.3`, with no resets before capture. The same RAW8 320x240, 10 ms, bandwidth 40, high-speed OFF test again produced zero frames, 14 SDK timeouts in 10.509 seconds, and six new `dwc_otg` USB resets. |
| Same camera/cable on Configuration B (Pi 3B+ Rev 1.3, kernel 5.10.103-v7+) | **PASS** | Direct SDK continuous video sustained 96.976 FPS at 320x240 (970 frames), 54.348 FPS at 640x480 (544 frames), and 13.526 FPS at 1280x960 (136 frames), each for about 10 seconds with 10 ms exposure, bandwidth 40 and high-speed OFF. All three runs reported zero timeouts and zero SDK-dropped frames. |
| Configuration B physical image and exposure control | **PASS** | Fresh 640x480 RAW8 frames were saved. At 64 us/gain 0 the frame ranged 9-25; at 512 us/gain 0 it ranged 102-235 with mean 164.36 and visible grayscale variation. This verifies real pixels and writable exposure control. |
| Configuration B browser MJPEG preview | **PASS** | The existing Camera Capture Lab was deployed with a Python-3.7-compatible environment and served advancing 640x480 video over LAN at about 56 FPS, with frame age around 7-16 ms, zero timeouts and zero capture errors. |
| Configuration B OpenCV 3.2 MJPEG AVI writer | **FAIL; disabled** | Starting recording terminated the service and left an incomplete 6.6 MB AVI without an index. The camera remained healthy. A tested `--disable-recording` mode now disables both recording buttons on this host; recording requires a separate FFmpeg or compatible encoder path. |

## What the evidence currently establishes

The dashboard, HTTP transport, buffer and recorder are not the source of the
failure: their synthetic path sustains approximately 20 FPS. The exact camera
is detected, opens, exposes controls, and can return normal INDI exposure-mode
FITS frames. The failure is now isolated specifically to the ASI SDK/INDI
**continuous-video** path on this Pi/kernel combination.

Allsky can recover occasional real frames by repeatedly tolerating SDK and USB
failures. KStars/INDI can also return exposure-mode FITS images without using
the broken video stream. Neither result is live video and neither is currently
tracking-ready. The project requires at least about 8 FPS for general live
tracking evaluation.

## What has been ruled out or substantially narrowed

The wording below is intentionally conservative. “Ruled out” means the item
cannot explain the observed failure by itself; it does not mean every related
edge case is impossible.

| Consideration | Status | Basis |
| --- | --- | --- |
| Dashboard JavaScript or browser rendering | **Ruled out as primary cause** | Isolated synthetic capture reaches about 20 FPS before any browser/tracker dependency |
| MJPEG preview or AVI recorder gating capture | **Ruled out as primary cause** | Producer uses a bounded newest-frame buffer; synthetic preview and 26/26-frame AVI passed |
| Camera absent, unsupported, or completely dead | **Ruled out** | SDK and INDI enumerate it, controls work, temperature updates, and FITS exposures return real images |
| Exposure duration alone | **Ruled out** | Short exposures and small ROIs still fail to sustain continuous video |
| Full-resolution payload alone | **Ruled out** | 640x480 and 320x240 streaming tests also fail |
| One specific Pi external USB receptacle | **Ruled out as the sole cause** | Moving the camera to a different connection point and rebooting reproduced zero frames, SDK timeouts and USB resets |
| Original OEM USB cable | **Ruled out as the primary cause** | A replacement data cable reproduced the same frame count, timeout count, elapsed time and six-reset pattern after a clean reboot |
| ASI120MM Mini camera hardware as the primary cause | **Ruled out** | The same physical camera sustains 13.5-97 FPS at three resolutions on Configuration B |
| Replacement cable as defective | **Ruled out** | The same replacement cable used in the failing Configuration A test passes high-rate streaming on Configuration B |
| Other USB peripherals inherently preventing capture | **Ruled out as a general explanation** | The Configuration B has additional USB HID, audio and Bluetooth devices yet still sustains the ASI stream on its separate 480-Mbit/s branch |
| RAW16 bandwidth alone | **Ruled out** | RAW8 continuous-video tests fail too |
| Automatic bandwidth alone | **Ruled out** | Manual bandwidth values from 40 through 95 were tested; the exact minimum-40 configuration failed |
| High-speed mode alone | **Ruled out** | Both ON and OFF were tested; bandwidth 40 plus high-speed OFF still reset/stalled |
| Binning choice alone | **Ruled out** | Bin 1 and bin 2 were exercised |
| Fixed, unrealistically short read timeout | **Ruled out** | Exposure-aware timeouts use roughly twice the exposure plus 500 ms |
| Active Ethernet traffic consuming the shared USB bus | **Ruled out for these tests** | The active network route was Wi-Fi |
| Pi undervoltage/throttling | **No evidence observed** | `vcgencmd get_throttled` returned `0x0` |
| External high-poll-rate USB peripherals | **Not present during tests** | USB tree showed the camera and Pi's internal LAN78xx path, not an external serial workload |
| Firmware fix intended for original full-size ASI120MM | **Not applicable** | This camera is the Mini (`03c3:120c`), not the original `03c3:120a`; no firmware was flashed |

The 200 MB usbfs buffer makes gross buffer starvation unlikely, especially for
320x240 RAW8, but the proposed 256 MB value has not been tested and is therefore
not marked ruled out.

## Current suspected causes

| Hypothesis | Confidence | Evidence still needed |
| --- | --- | --- |
| Newer Configuration A kernel/OS USB behavior | **Leading hypothesis** | Kernel 6.18/Trixie fails while kernel 5.10/Buster Configuration B succeeds with the same camera and cable |
| ZWO SDK implementation/version incompatibility | **Leading co-hypothesis** | The two hosts use different SDK environments; an isolated cross-version test is needed before attributing the result to the kernel |
| Individual Raspberry Pi board/USB hardware difference | **Still possible** | The hosts are both Pi 3B+ but are different revisions/boards; cross-boot or matched software is required to isolate hardware |
| Pi 3B+ `dwc_otg`/internal-hub interaction with the ASI bulk stream | **Confirmed environment-sensitive behavior** | Both use `dwc_otg`; the newer host fails while the older host streams after an initial reset |
| Cable/signal-integrity or camera hardware defect | **Substantially ruled out** | The same camera and replacement cable sustain high-rate streaming on Configuration B |
| Camera firmware defect specific to this unit | **Possible but unproven** | Must be evaluated without applying incompatible original-ASI120 firmware |
| Application-side scheduling or CPU load | **Secondary, not the present first-frame blocker** | Real-time capture/deques help once frames flow; they do not explain repeated USB resets before sustained delivery |

No current evidence justifies stating that the Pi USB controller is definitively
the sole cause. It is the strongest hypothesis, not a completed root-cause
finding.

## Comparison with published full-rate examples

- ZWO specifies up to 35 FPS at the ASI120MM Mini's full 1280x960 resolution,
  and states that smaller ROIs can run faster. This is a camera capability, not
  evidence that the same rate has been demonstrated on a Pi 3B+.
- The official `python-zwoasi` example stops exposure mode, calls
  `ASIStartVideoCapture()` once, then reads with `ASIGetVideoData()` through
  `capture_video_frame()`. It is an API example, not a sustained Pi 3B+
  benchmark.
- The `seeing-things/zwo` high-performance capture program is materially
  different: it bypasses the vendor implementations of
  `ASIStartVideoCapture()` and `ASIGetVideoData()`, starts an ASI178 stream with
  device-specific USB control transfers, and uses two asynchronous libusb bulk
  transfers, a reusable frame pool, separate preview/AGC/disk queues, and a
  real-time-priority camera thread. Its current source recognizes ASI178 product
  IDs and includes sensor-specific register writes; it is not directly usable
  for the ASI120MM Mini without protocol work.
- KStars' published ZWO instructions demonstrate ordinary INDI frame capture.
  That agrees with our passing FITS previews but does not establish live-video
  throughput.
- Allsky explicitly warns that ASI120-series cameras are not recommended because
  of their tendency to produce poor-quality results. Its recovery loop supplies
  occasional frames here, not full-rate streaming.

Published streaming architecture therefore confirms what the desired producer
should look like, but no reviewed example yet proves full-rate video on this
exact ASI120MM Mini, Pi 3B+, kernel, and SDK combination.

## Settings already evaluated against the Pi USB hypothesis

- Camera is the Mini (`03c3:120c`), so firmware intended for the original
  full-size `03c3:120a` must not be flashed.
- The active network route is Wi-Fi; no external high-poll-rate USB serial
  device is attached. The internal LAN78xx remains physically on the shared Pi
  USB tree.
- Power/throttle status is `0x0`.
- `usbfs_memory_mb` is 200. Increasing it to 256 is a reasonable reversible
  check, but 200 MB is already far larger than the tested 320x240 RAW8 buffers
  and does not explain failure to sustain the first transfer sequence.
- Exposure-aware video timeouts use the SDK-recommended pattern of roughly two
  exposure periods plus 500 ms.
- Bandwidth values 40 through 95, high-speed ON/OFF, RAW8, multiple ROIs,
  binning modes, and exposure durations have been exercised. The exact
  conservative combination of bandwidth 40 plus high-speed OFF also failed.
- Kernel logs repeatedly show the ASI USB device being reset by `dwc_otg` during
  failed video and repeated exposure tests. This strongly supports a Pi
  USB/SDK streaming interaction, but does not by itself exclude a cable, camera,
  SDK-version, or firmware defect.

## Changes deliberately not made

- **No camera firmware was flashed.** Compatibility firmware discussions found
  for the older original ASI120MM/MC do not establish that such firmware is safe
  for this ASI120MM Mini.
- **No boot parameter was changed.** A reversible
  `dwc_otg.fiq_fsm_enable=0` test was prepared but not applied. The current boot
  command line remains unchanged.
- **The telescope INDI service on port 7624 was not replaced.** Camera testing
  uses the separate port 7626 and abstract socket `/tmp/indiserver-asi`.

## Remaining work

The direct SDK transport issue is solved for Configuration B. Current
release work is tracked in [`TODO.md`](../TODO.md): sustained capture and
disconnect-recovery tests, service/autostart verification, FFmpeg recording,
independent workers for simultaneous camera roles, and live Bridge/motor
tracking.

The following are optional **Configuration A compatibility research**, not generic
steps for the working Configuration B path:

1. Cross-test the known-working ARMv7 SDK against Configuration A without
   replacing its system library.
2. Compare matched OS/kernel/SDK versions across both Pi 3B+ boards.
3. Evaluate `usbfs_memory_mb`, `zwo_fixer`, DWC FIQ and alternate SDK releases
   only as isolated, reversible matrix rows if Configuration A must host ZWO.
4. Retain INDI exposure mode and Allsky only as diagnostics. Neither is required
   by the passing direct-SDK dashboard.

## Intended production architecture

The production design must preserve every camera family and isolate camera
faults from telescope motion:

```text
Camera discovery/configuration
  |-- Picamera2/CSI worker
  |-- generic V4L2/UVC worker
  `-- ZWO worker (direct stream preferred; INDI exposure fallback diagnostic)
             |
             v
  bounded latest-frame transport / shared memory
             |
      normalized Frame object
  (pixels, monotonic timestamp, sequence, controls, health)
       /          |             \
      v           v              v
 tracking      browser        recorder
 worker        preview        / telemetry
      |
      v
 target state + pixel error + confidence
      |
      v
 nonblocking mount controller -> Celestron Bridge/AUX
```

Architecture rules:

- Each enabled camera role owns an independently supervised process. An SDK
  hang or USB reset may restart that camera worker without stopping the Bridge,
  dropping the motor link, or disabling other camera families.
- Capture is never gated by preview, recording, tracking, FITS conversion, or
  network clients. Slow consumers receive the newest frame and older frames are
  discarded.
- Frames carry monotonic capture time, source sequence, exposure/gain/ROI,
  dropped-frame count and health state. Wall-clock time is additional metadata,
  not the control-loop clock.
- Camera roles remain explicit: Primary tracking, Preview/acquisition, and
  Imaging/recording. Only a healthy Primary source may drive tracking output.
- INDI exposure mode and Allsky recovery are fallback adapters, not substitutes
  for a verified continuous ZWO stream.
- The browser consumes a reduced-rate preview; the tracker may consume the
  newest native grayscale ROI; the recorder receives its own bounded queue.
- Telescope control remains asynchronous. Encoder polling is watchdog telemetry,
  not a gate before every camera frame or motor command.

## Long-term integration roadmap

### Phase 1 - establish a dependable frame producer

- **Complete on Configuration B.** Direct SDK capture passed at three
  ROIs, and both Camera Capture Lab and the full dashboard delivered fresh
  browser-visible frames.
- The Configuration A compatibility branch remains optional host research.

### Phase 2 - productionize the ZWO worker

- Move camera ownership into a separate supervised process.
- Use reusable buffers/shared memory and a bounded newest-frame channel.
- Implement configuration profiles for ROI, RAW8/RAW16, exposure, gain,
  bandwidth and high-speed mode with camera-reported ranges.
- Report `STARTING`, `LIVE`, `DEGRADED`, `STALE`, `RECOVERING` and `FAILED`
  states without freezing the dashboard.
- Preserve CSI and V4L2 workers unchanged.

### Phase 3 - integrate live preview and recording

- **Live preview integration is complete on Configuration B.** The full dashboard reports
  camera identity, actual exposure/gain, hardware limits, frame rate and state.
- Replace the incompatible Configuration B OpenCV 3.2 AVI writer with a bounded FFmpeg
  recording process, then verify saved output without reducing producer FPS.
- Add camera selection and independent role assignment for simultaneous cameras.

### Phase 4 - enable optical tracking

- Reuse the existing click-to-lock/tracker interface on the ZWO grayscale frame.
- Validate mapping/learn, target loss, reacquisition and manual center override
  with motor output OFF first.
- Then perform bounded terrestrial and below-70-degree celestial tests through
  the Bridge while logging frames, target confidence, commands and encoders.

### Phase 5 - soak, recover and release

- Run at least a 30-minute camera-only soak and a one-hour integrated
  camera/Bridge soak with no unrecovered camera stall or unintended motor-link
  release.
- Inject camera disconnects and verify camera-only recovery.
- Reboot the Pi and confirm dashboard, Bridge and camera workers become usable
  automatically without a desktop login.
- Update installation, troubleshooting and hardware compatibility documentation,
  then commit and deploy to the Pi.

## Core-functionality acceptance gates

The ZWO backend becomes eligible for Primary tracking only when all gates pass:

1. At least **8 measured FPS** at the selected tracking ROI for 30 minutes;
   15-20 FPS remains the preferred tracking target.
2. No repeating USB-reset loop; any injected disconnect recovers without
   restarting the Bridge or whole dashboard.
3. Frame sequence and monotonic timestamps advance without stale-frame reuse.
4. Preview and recording can run concurrently without materially reducing
   capture FPS; the saved recording decodes completely.
5. CSI/Picamera2 and V4L2 operation remain available when ZWO is absent, disabled
   or failed.
6. Tracking receives only fresh Primary frames and visibly freezes/coasts under
   the configured lost-frame policy instead of hunting on stale imagery.
7. A full reboot-to-ready test passes and exposes actionable status/recovery
   controls in the web interface.

The ZWO live-camera core is running on Configuration B. The unchecked gates concern
recovery, recording, simultaneous cameras and closed-loop telescope tracking;
KStars exposures and Allsky recovery remain historical diagnostics.

## End state after the November 29 integration

- The full Celestron Telescope Optical Tracking Control dashboard is running on Configuration B at
  port 8000 with the ASI120MM Mini as `zwoasi:0`.
- A five-second verification interval advanced 134 processed frames; the
  dashboard reported about 24-25 FPS at 640x480 with a 30 FPS requested cap.
- The MJPEG endpoint delivered 385 KB during a three-second bounded read.
- The SDK reports working automatic and manual exposure and gain controls,
  exposure range 64-2,000,000,000 microseconds, and gain range 0-100.
- Resolution choices use SDK-reported sensor dimensions. FPS choices are
  explicitly labeled tested application presets/requested processing caps,
  because ASICamera2 does not advertise a definitive FPS table.
- The reboot-only `Camera removed` failure was caused by the USB node returning
  as `root:root 0664`. `deploy/99-zwo-asi.rules` now persistently grants access
  only to ZWO vendor `03c3`; a reboot is no longer dependent on an ad-hoc chmod.
- Direct SDK capture is the normal backend. Allsky remains an explicit
  `ZWO_ALLSKY_CAPTURE_ENABLED=1` diagnostic fallback and is not selected merely
  because its executable is installed.
- The standalone Camera Capture Lab remains a separate port-8010 diagnostic;
  it must not run concurrently with the full dashboard because one process owns
  the camera.
- Bridge/motor integration was not tested on this Configuration B run: no Control Bridge
  service was listening on port 2000, and the dashboard correctly reported the
  motor link unavailable while video continued.

## Release gate

The ASI120MM Mini live-preview backend is operational on Configuration B. Sustained
30-minute capture, concurrent recording, injected disconnect recovery,
reboot-to-autostart, and live Bridge/motor tracking remain release gates.
