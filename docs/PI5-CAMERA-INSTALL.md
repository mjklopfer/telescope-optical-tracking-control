# Raspberry Pi 5 camera installation and verification

## Verified on fresh Trixie arm64, December 7, 2026

The Raspberry Pi 5 Model B Rev 1.1 ran Raspberry Pi OS Trixie arm64, kernel `6.18.65+rpt-rpi-2712`, Python 3.13.5, OpenCV 4.10.0, NumPy 2.2.4, Picamera2 0.3.39 and libusb 1.0.28. The restored applications used new Python environments and the same stock AArch64 ASI SDK 1.41.0.0 binary as the Bookworm trial. [Native results, dashboard samples and snapshot sequences](evidence/2026-12-07-trixie-arm64/camera-results.json)

| ZWO ROI | Standalone RAW8, 12 s | Requested dashboard FPS | ZWO into buffer | Dashboard processed | CSI into buffer at 640×480 |
| --- | --- | ---: | ---: | ---: | ---: |
| 640×480 | 655 frames, 54.52 FPS | 30 | 56.03 FPS | 29.90 FPS | 32.43 FPS |
| 1280×960 | 164 frames, 13.62 FPS | 20 | 14.01 FPS | 14.01 FPS | 32.43 FPS |

The native trials used 10 ms exposure, gain 0, bandwidth 40 and bin 1. Each recorded one read timeout, one USB reset in the kernel log and zero SDK-reported dropped frames. During each one-minute dashboard run, all three counters advanced at every two-second sample. Both camera endpoints returned successive JPEGs at the selected sizes. The preview WebSocket returned successive JPEGs, and the viewer on port 8010 served its page. Automatic exposure and the original 640×480 primary camera settings were restored after the test.

The Bridge, dashboard, camera viewer and INDI server were running and enabled at login, with user lingering enabled for unattended startup. The INDI AUX driver answered a property query. The Bridge management endpoint responded while the upstream Wi-Fi connection retried after a reset. Physical telescope motion and tracking accuracy require a separate run with fresh encoder feedback.

### OV5647 timed stills on the Pi 5

| Capture resolution | Driver maximum | Confirmed exposure in the saved frame |
| --- | ---: | --- |
| 640×480 | 4.600499 s | 4.600232 s, color PNG from the dashboard |
| 2592×1944 (full sensor) | 3.066985 s | Maximum-duration capture pending |

These limits apply to the configured sensor mode. The camera verification log records the original microsecond values. [Camera test results](evidence/2026-12-07-trixie-arm64/camera-results.json)

### OV5647 telescope color shading

The operator observed a green center and pink edges through the telescope. The Pi 5 loaded `/usr/share/libcamera/ipa/rpi/pisp/ov5647.json`. Its red and blue shading tables each contain 1024 entries per reference illuminant. In the 5000 K table, the central 4×4 samples averaged 1.557 for red and 1.253 for blue. The four 3×3 corner patches averaged 1.853 and 1.166 respectively. These are calibration coefficients. The sensor's actual color response through this telescope still needs a flat-field measurement.

In the dashboard, **Settings → Exposure and gain → Still image and color** offers **Disable lens shading** and **Restore stock correction** on the single-CSI Pi 5 setup. The OV5647 delivered 640×480 frames with both settings. With white balance locked on the same scene, center/outer median red-to-green ratios were 0.844/1.449 with stock correction and 0.844/1.121 with correction off. The ZWO acquisition stream continued during the switch. The scene comparison demonstrates a change in the processed image. A uniformly illuminated flat is still needed to calibrate the correction.

On December 7 at 14:56:20 Pacific, the browser requested stock correction. The Pi loaded the factory file and then reported a CSI frontend timeout at 14:56:22. The dashboard process and the ZWO stream continued. The recovery path now detaches Picamera2's headless preview after a timed-out request so Stop can run directly. A subsequent stock → off → stock comparison on an approximately uniformly lit field returned frames at all three settings. With exposure fixed at 29,970 µs, analogue gain 8 and white balance locked, the outer/center ratio of red-to-green was 1.70, 1.11 and 1.68 respectively (five JPEG frames per setting). The field was dim and serves as a comparison rather than a calibration flat. The underlying intermittent CSI timeout remains under investigation.

For a comparison, illuminate the aperture uniformly, keep the telescope optics, focus and sensor mode fixed, and hold exposure, gain and white balance constant. Capture a Bayer DNG and a processed image using stock tuning, then repeat with a private copy of the tuning file with the `rpi.alsc` block removed. Compare center and edge red/green and blue/green ratios in both processed images. For the raw comparison use bias- or dark-corrected, unclipped Bayer samples. Keep the stock tuning available and verify any calibrated replacement on a second flat. The dashboard saves processed PNGs. Standalone `rpicam-still --raw` saves a DNG alongside its processed image and needs exclusive access to the camera. [Raspberry Pi camera software](https://www.raspberrypi.com/documentation/accessories/camera-software.html) · [Camera Algorithm and Tuning Guide](https://datasheets.raspberrypi.com/camera/raspberry-pi-camera-guide.pdf)

## Verified on Bookworm arm64, December 7, 2026

Pi 5 Model B Rev 1.1, Ethernet, kernel `6.12.119+rpt-rpi-2712`, Python 3.11.2, OpenCV 4.6.0, NumPy 1.24.2, Picamera2 0.3.31, libusb 1.0.26, zwoasi 0.2.0 and native AArch64 ASI SDK 1.41.0.0. The Mini was on USB and the OV5647 on CSI. [Measured samples](evidence/2026-12-07-bookworm-arm64/camera-results.json)

| Test | Result |
| --- | --- |
| ZWO standalone, 640×480 RAW8 | 654 frames in 12.01 s, 54.44 FPS |
| ZWO standalone, 1280×960 RAW8 | 164 frames in 12.04 s, 13.62 FPS |
| CSI standalone | `rpicam-still` captured a valid 640×480 JPEG |
| ZWO primary and CSI secondary simultaneously, both 640×480 | In 60.26 s, ZWO raw 56.04 FPS, ZWO processed 29.87 FPS with 30 requested, CSI raw 34.40 FPS. Every counter advanced at every sample. |
| Viewer and API | Both role-specific JPEG endpoints returned advancing sequence numbers and valid JPEGs. The viewer on port 8010 served its page and its dashboard WebSocket returned successive JPEGs. |
| Telescope | Bridge management verified, and both motors briefly supplied position replies. Feedback later went stale. Physical motion remains unverified for this installation. |

Both standalone ZWO tests used 10 ms manual exposure, gain 0, bandwidth 40 and bin 1. Each recorded one read timeout, zero other errors and zero SDK-reported drops. The dashboard test used the same manual exposure, then restored automatic integration. With the camera reporting about 129 ms automatic exposure, the measured rate was 7.77 FPS. Compare camera integration time as well as ROI when comparing performance.

## Restore onto a fresh card

1. Install 64-bit Raspberry Pi OS, configure the login and SSH in Imager and boot with Ethernet. Check the board, OS and **userspace** before selecting an SDK.

   ```sh
   tr -d '\0' </proc/device-tree/model; echo
   cat /etc/os-release
   dpkg --print-architecture
   uname -r
   ip -br addr
   ```

2. On a machine using the private application restore bundle, copy the archive and its checksum file to the new user's home, verify with `sha256sum -c SHA256SUMS`, and extract there on a fresh install. It contains both project trees, profiles, systemd unit files, SDK binary and header, local INDI driver source, package manifests and benchmark evidence. Restore the consistent SQLite backup from `bookworm-restore/baseline/connection-profiles.sqlite` into `~/.cosmos90gt/connection-profiles.sqlite`. The dashboard is stored as `~/vision-tracking`. Create `~/telescope-optical-tracking-control` as a symlink to it. Keep this bundle off the SD card and private. For a source install, place this project and the [Bridge](https://github.com/mjklopfer/celestron-telescope-network-control) at their respective service paths.

3. Install the distro camera stack, Python and build tools. The `--system-site-packages` environments below let the dashboard use the distro's matching OpenCV, libcamera and Picamera2 packages.

   ```sh
   sudo apt-get update
   sudo apt-get install -y python3-venv python3-pip python3-opencv python3-numpy python3-picamera2 python3-psutil python3-serial rpicam-apps libusb-1.0-0 build-essential cmake curl ffmpeg v4l-utils kstars indi-bin libindi-dev libnova-dev libgsl-dev libev-dev libcfitsio-dev zlib1g-dev
   cd ~/celestron-telescope-network-control
   python3 -m venv --system-site-packages .venv
   .venv/bin/pip install -e '.[mcp]'
   cd ~/telescope-optical-tracking-control
   python3 -m venv --system-site-packages .venv
   .venv/bin/pip install -e . 'zwoasi==0.2.0' 'mcp>=1.9,<2'
   ```

4. Install the AArch64 SDK, USB permissions and the matching benchmark header. The restore bundle keeps both SDK files in `~/bookworm-restore/arm64`. To obtain the tested pair independently, download [the binary and header from this INDI vendor revision](https://github.com/indilib/indi-3rdparty/tree/aea4ed76a791f7b70e8b44e9b43c89d6deb68837/libasi).

   ```sh
   cd ~/bookworm-restore/arm64
   echo '3ecf511979ed571131e7d7f4a467112aba21940b4dc91d63bd109b9683bf67c4  libASICamera2.bin' | sha256sum -c -
   file libASICamera2.bin
   sudo install -m644 libASICamera2.bin /usr/local/lib/libASICamera2.so
   sudo install -m644 ~/telescope-optical-tracking-control/deploy/99-zwo-asi.rules /etc/udev/rules.d/
   sudo ldconfig
   sudo udevadm control --reload-rules
   sudo udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=03c3
   ```

5. Before starting any service that opens the cameras, establish the native baseline. These invocations match the Bookworm tests and use the benchmark's 250 ms read timeout.

   ```sh
   lsusb
   rpicam-hello --list-cameras
   rpicam-still -n -t 2000 --width 640 --height 480 -o /tmp/csi.jpg
   file /tmp/csi.jpg
   cd ~/bookworm-restore/arm64
   g++ -O2 -I. ~/telescope-optical-tracking-control/tools/zwo_video_benchmark.cpp -L/usr/local/lib -lASICamera2 -o video-bench
   ./video-bench 12 640 480 1 10000 40
   ./video-bench 12 1280 960 1 10000 40
   ```

6. For the restored KStars/Ekos setup, build the saved INDI 1.9.9 AUX driver against the installed INDI development package. This build succeeded on both 64-bit releases. The bundle includes the matching simulator launcher at `~/.local/bin/cosmos-ccd-simulator`. Confirm the address in the INDI configuration points at the Pi's Bridge if DHCP assigned the Pi a new address.

   ```sh
   cd ~/bookworm-restore
   cmake -S indi-3rdparty-1.9.9/indi-celestronaux -B build-aux -DCMAKE_INSTALL_PREFIX=/opt/indi-cosmos-1.9.9 -DCMAKE_BUILD_TYPE=Release
   cmake --build build-aux -j3
   sudo cmake --install build-aux
   ```

7. In `~/.config/telescope-optical-tracking-control/environment`, set `ZWO_ASI_LIB=/usr/local/lib/libASICamera2.so`. The tested startup settings selected `zwoasi:0` at 640×480, 30 requested FPS and USB bandwidth 40. Check the active Bridge profile before starting the restored units.

   ```sh
   ~/celestron-telescope-network-control/.venv/bin/python ~/celestron-telescope-network-control/connection_profiles.py route
   cd ~/telescope-optical-tracking-control
   .venv/bin/python tools/runtime_preflight.py --json --require-feature-tracker
   sudo loginctl enable-linger "$USER"
   systemctl --user daemon-reload
   systemctl --user enable --now celestron-bridge telescope-vision-dashboard camera-capture-view cosmos-indi
   ```

8. Open the dashboard on port 8000. Select the ZWO as primary and start the OV5647 as the secondary acquisition camera. Check for advancing `raw_frame_sequence`, processed `frame`, and `secondary_cameras.acquisition.buffer.sequence` in `/api/status`. Fetch `/api/camera/active/frame.jpg` and `/api/camera/acquisition/frame.jpg` twice and compare their `X-Telescope-Frame` headers. Open the viewer on port 8010 and confirm a live image. For a motor check, independently confirm both encoder replies are fresh before a bounded move.

## Interpreting the earlier 32-bit results

The previous Pi 5 used Trixie **32-bit userspace**. SDKs **1.18, 1.20.3, 1.26, 1.39, 1.40 and 1.41** all had zero-frame or repeated-timeout video trials. The 1.18 demo also displayed zero FPS. The integrated dashboard briefly acquired frames and then stalled. SDK 1.41 in a temporary arm64 root on that kernel returned zero frames. An experimental libusb event-processing run with 1.41 produced 823 frames in 15.02 s. The clean 64-bit installation subsequently streamed using stock SDK 1.41. Several variables changed together, so the cause of the earlier failures remains open. [Earlier observations](CAMERA-FAILURE-PATHS.md)

With one SD card, verify an off-card backup before reimaging. The application bundle permits a reinstall. A complete card image is needed for an exact OS rollback. For a comparable trial, record the image release, userspace architecture, kernel, SDK checksum, libusb version, camera USB port and power configuration. Run both standalone tests on the fresh image first, then repeat the dual-camera dashboard test at the same exposure.

Bookworm arm64 on this Pi already has an 8-byte `time_t` and 8-byte pointers. Debian's Trixie time ABI transition affects third-party binaries on armhf and armel. For Trixie arm64, restore the portable profiles, create new virtual environments, use distro-native camera packages, rebuild the INDI driver against the target release and repeat the test with the same AArch64 vendor SDK. [Debian release notes](https://www.debian.org/releases/trixie/release-notes/whats-new.html)
