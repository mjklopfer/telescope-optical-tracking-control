# Telescope Optical Tracking Control — operator guide

This guide covers normal use of the optical dashboard. It assumes the companion
Celestron Control Bridge is installed and configured for the mount.

For a fresh Pi 5 or a replacement SD card, follow the [64-bit Raspberry Pi OS installation and camera checks for Trixie and Bookworm](PI5-CAMERA-INSTALL.md). Open port 8000 on the Pi for the dashboard and port 8010 for the camera viewer. The Bridge reports telescope readiness separately from camera acquisition.

## Mac webcam sanity check

The built-in FaceTime camera can check the dashboard preview and feature lock on a Mac without connecting a telescope. From the project directory in the Mac's desktop Terminal, use the desktop vision dependencies and select webcam index 0 explicitly:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[desktop-vision]'
.venv/bin/python tools/vision_dashboard.py --mode display-only --source v4l2 --device 0
```

Open `http://127.0.0.1:8000` and click a distinctive feature. **macOS requires camera approval** for the launching app. Choose **Allow** when the Mac prompts. If access was denied, enable the app under **System Settings → Privacy & Security → Camera** and relaunch it. During verification, macOS listed the FaceTime HD camera and synthetic tracking worked while the webcam still returned zero frames pending approval. Telescope guiding and ZWO acquisition require separate hardware tests.

## Finding live controls

Use **Settings** in the right panel to select **Camera selection**, **Exposure and gain**, **Tracking aim**, or **Learn and verify mapping**. Changing this menu only changes what is visible. The target lock, camera, motor link and any unapplied settings remain as they were. **Help** opens a short explanation for the selected task by tap, click or keyboard. Start, Stop, Clear Target and manual pointing remain beside the image.

Under **Tracking aim**, **Aim and slew rate** contains the aim point, image click behavior, Center selected point and maximum automatic tracking rate. **Target selection and image** contains the tracker, candidate filters, image curve, lock box size and exposure during lock. **Dynamic Tracking Parameters** opens approach, braking and the other tuning controls. Manual jog speed is beside the direction buttons under **Manual pointing**.

Within **Dynamic Tracking Parameters**, use **Adjustment** to show one set of controls. The default view is **Approach and braking**. **Independent-axis priority** is available only with independent-axis motion. In vector mode a single taper scales both mount-axis components to preserve the calibrated path. There are no independent azimuth and elevation ramp settings. Directional backlash is maintained separately for each motor.

| Adjustment | Operator use |
| --- | --- |
| Approach and braking | Set where the correction begins to taper in pixels, the minimum step fraction and the taper exponent. The ramps limit how quickly the scale changes. Turning distance taper off disables the zone and exponent. The minimum still affects reversals, and the ramps still apply. A capture brake resets commanded speed to zero and retains the backlash position. |
| Control response | Choose a response preset or adjust position gain, derivative braking, look-ahead and deadband. |
| Vibration and backlash | Set the image jitter threshold and inspect the estimated gear engagement for each axis. |
| Lost target | Choose whether to stop, coast briefly, or return to the last encoder position. After optical recovery expires, select the target again. |
| Travel boundary | Apply captures fresh encoder positions as the session origin. Loading a profile with a boundary rebases that origin. |
| Saved profiles | Save or recall the method and its tuning. Stop tracking before loading a profile. |
| Independent-axis priority | Prioritize the axis with the larger calibrated mount error. Secondary scale zero waits to correct the smaller error. |

**Recover Telescope Link** is next to the tracking prerequisites above the live view. The Tracking line reports the affected connection and the next action. Expand **Control Bridge and telescope link diagnostics** for encoder age, retry counts and Bridge management controls.

**Raw camera acquisition** counts complete frames delivered by the camera backend into its own circular buffer. **Tracking frame rate** counts processed frames. **This browser display rate** counts distinct preview images drawn by this tab. Each viewer can select full width, 640-pixel preview, or Off. The tracking image retains its full field and resolution. External MJPEG and full-resolution snapshot clients can continue using their existing endpoints.

**Camera buffer** selects 8, 16 (default), or 24 frames for this session. The setting carries across camera and format switches. A depth change keeps the newest frames. A reopened camera starts a fresh ring using its new frame shape. The camera may pause while the driver switches formats. Each slot holds the backend's delivered array, such as ZWO RAW8 or OpenCV-decoded USB video. The tracker skips older frames whenever processing is slower. The skip counter counts samples bypassed by the tracker since the current camera opened. Frame age at publication measures elapsed time from buffer acquisition to the tracking result. The status API exposes the newest acquisition age separately, including while the tracker is busy. The ring provides timestamped history for future motion analysis. The current tracker uses individual frames. Focus is sampled across the field at most twice per second.


## Motion coordination

In Live Mode, **Start Tracking** turns yellow when the target is locked, the primary camera is delivering frames, the measured mapping is available and both encoders are live. Click it to begin. The button turns green while tracking is active. If the motor link drops, the highlight clears and the button reports the current state, such as **Awaiting encoders**, **Reconnecting** or **Retrying link**. The line below gives the next action.

Above **Start Tracking**, choose **Mount tracking method**. **Coordinated vector** is
the default. Select **Independent axes (legacy axis-by-axis)** to use the previous
controller. Stop Tracking to change methods. A saved Dynamic Tracking profile
includes the chosen method and its tuning. With a selected target, the measured mapping gives the azimuth and
elevation direction to the aim point. The controller uses a common speed limit
and braking response to advance along that direction. Both axes enter the
capture radius together for a stationary feature. Each waypoint goes through the existing position
dispatcher. Actual travel and arrival times depend on the two mount motors.

Open **Tracking method and precision → Target path** with tracking stopped.
**Straight lead** projects the recent direction for one dispatch interval.
**Observed arc** starts with the same lead. Once at least six fresh samples show a
turn larger than the jitter threshold, the controller checks whether the fitted
curve predicts the newest observation more accurately than a line. A qualified
curve steers the next paired AZ/EL waypoint. During a turn, the controller
blends the closing velocity toward the target's velocity and recomputes the
intercept at each dispatch. Extra gear take-up on either axis is limited to
the optical error still visible in that direction. The motion status reads **following
arc** while the fit is in use. A stationary feature, uncertain turn or long
gap gives the controller no basis for curved lead. Both modes use the existing
optical lock, slew cap and loss timeout.

New configurations select Observed arc. Older saved profiles open with Straight
lead. To keep a new choice, save the Dynamic Tracking profile. For a comparison,
use the same profile, camera resolution, aim and speed cap in both runs. Record
the centroid error and actual encoder travel through a turn.

**Backlash control → Mount firmware only** bypasses the dashboard's adaptive
gear take-up on reversals. The ordinary optical correction and precision servo
remain active. This selector leaves the mount's four native settings as loaded.
Use the Bridge's motor settings readback to record them before comparing modes.
The Learn measurements are in degrees. Native compensation uses four 0–99
integers that require separate reversal trials.

When changing resolution, the dashboard prefers a native measurement for each
axis. It can combine azimuth from one resolution with elevation from another
for the same camera, mount and preview orientation. On a ZWO unbinned ROI the
pixel scale stays constant. Other cameras may resize or bin the image, so a
borrowed scale is approximate. The mapping indicator lists the source sizes.
Verify compares each retained axis at the new resolution. An accepted Fine Tune
updates its measurement there. The profile file retains the individual sizes,
and the JSONL audit records the saved axis measurements and matrix.

**Precision Track** is an optional choice under **Tracking accuracy**, beside
the mount tracking method. Center aim uses the center cross. Hold aim uses the
selected feature’s original image position. Standard capture remains the
default. Precision Track uses the median of three recent centroid errors on
the final approach and corrects a persistent offset inside the standard
20-pixel capture area. With a 3-pixel radius, an active final approach aims for
the inner 1.5 px before holding. Once settled, corrections resume when the
filtered centroid leaves the full 3 px. The radius is adjustable.
The optional post-move shake filter holds correction on a substantial reversal
in the two seconds after a tracking command. A steady offset can resume
correction as soon as the samples agree. Save the settings in a Dynamic
Tracking profile to recall them. Actual accuracy depends on image sampling,
mount backlash and the repeatability of the selected feature.

For a moving object with a known initial direction, select the feature with
vector tracking stopped, click **Draw starting direction**, and drag toward
the direction the object is traveling in the preview. Purple arrows show the
heading from the green centroid. Release to set it, then click **Start Tracking**.
During acquisition the controller can bias the approach by up to three image
pixels in that direction. The bias fades over 0.75 seconds and measured
motion takes precedence. The gesture supplies a direction only. Normal
click-and-hold still performs manual target placement.

During tracking, the controller combines the mapped image offset with the
encoder position to estimate where the selected feature is moving. Two
successive intervals with displacement above the jitter threshold provide
speed evidence. The controller reserves speed for that drift while closing
the remaining gap. Consistent headings add one command period of lead.
On a sharp turn the speed estimate can persist while the directional lead
falls toward zero. The selected slew limit still applies.

An unexpected jump gets checked against recent image motion before it can
steer the mount. A distant rejected box follows the selected lost-lock
behavior. **Settings → Dynamic Tracking Parameters → Lost target → Motor loss/coast interval** sets the motor
recovery budget (0.25 seconds by default, adjustable up to 5 seconds). The
optical search allows six recent credible frame intervals from the last lock,
bounded to 1–5 seconds and at least the chosen coast interval. At 0.7 seconds
per processed frame this gives 4.2 seconds to confirm the original feature.
After a recent mount command, a wider search can recover a displaced patch
when surrounding textured features also support the shift. With **Predictive coast**, the mount
continues along the last credible drift for at most the selected motor coast interval. During a coordinated centering move on a stationary feature, the mount can finish its last finite step at the same speed setting. The **0.75 s** option tolerates short gaps during the approach. The camera can keep searching until the optical deadline. The dashed amber box shows where the camera is looking. The audit log records the identity check at the start of a gap and its duration when lock returns.
While vector tracking is armed, the feature tracker searches
for the original patch along the short path from its trusted position to its
expected position. It requires two consistent matches and rejects competing
matches with similar scores. A confirmed return before the deadline turns the
box green and continues the track. At the deadline the dashboard reports
**Target lost**, removes the recovery box and stops optical tracking. The
motor link stays connected. Click the target again and press **Start Tracking**
to begin a new run. Allow time for two camera frames when choosing the interval.
Threshold tracking uses position and its reserved object ID. Visually identical
points crossing within the position tolerance can still be ambiguous.
The status API reports the motion estimate in `hardware_loop.observed_target_motion`. For tuning, the
latest centroid check in `hardware_loop.target_identity_check` reports the
prediction error, expected travel, jitter threshold, gross jump limit (pixels)
and whether the movement agreed with a measured whole-frame shift.

To compare the previous response, stop tracking, choose **Independent axes**,
then start tracking again. Its priority settings appear under **Dynamic Tracking Parameters → Independent-axis priority**. Save a named Dynamic Tracking profile to retain your mode across
restart. Startup uses vector mode with tuning from older profiles. Explicitly
loading one of those older profiles selects the historical independent mode.

## Open the dashboard

Browse to `http://<raspberry-pi-address>:8000/`. A normal ready state shows:

- a live camera frame;
- **CONNECTED**;
- fresh azimuth and elevation encoder values;
- **MOTOR LINK READY** or the equivalent ready message;
- tracking OFF until the operator starts it.

If the page or camera is still initializing, wait for the status text to finish
before starting motion. The dashboard remains usable while a camera or Bridge
recovery is in progress.

## Choose the camera

1. Under **Settings → Camera selection**, choose the camera, role and resolution.
2. Press **Switch live camera**. If that camera is already serving a secondary role, the button names the feed that will end. For a format or role change on the current camera, press **Apply camera settings**.
3. Check **Camera device** and the live frame rate to confirm capture on the selected device.

**Camera buffer** and **Browser preview** apply immediately. The buffer setting changes the live and secondary capture rings for this session. Browser preview size applies to this browser. **Refresh camera list** updates the inventory. **Recover active camera** reopens the current feed.

Camera controls are populated from the selected backend. Unsupported controls
are shown as unavailable rather than borrowing values from another camera.

On Raspberry Pi OS Buster, `picamera:0` provides CSI-camera compatibility through
the established `picamera`/MMAL stack. It remains an equal selectable backend
alongside ZWO and USB/UVC cameras; selecting it does not remove or replace those
camera families.

## Exposure and gain

Automatic exposure/gain can be used for acquisition. When a target is locked,
**Exposure while target is locked** freezes the current exposure and gain. Select the behavior and click **Apply lock-exposure setting**.

| Freeze exposure | Persistent lock | Editable timing field | Camera behavior |
| --- | --- | --- | --- |
| On | Unchecked (default) | Freeze expiration (default 30 s) | Restores the previous exposure controls when the timer expires or the lock ends. |
| On | Checked | Reacquisition grace (default 0.75 s) | Holds throughout the lock. Reacquisition before the grace deadline keeps the same exposure and gain. |
| Off | Disabled | Neither | Restores the previous camera controls. |

The inactive numeric field is greyed out. Set grace to zero for immediate release on loss. **Clear target lock** releases a target exposure hold immediately. The grace period applies to the camera exposure hold only. Training has its own exposure freeze.

For ZWO cameras:

- **Low-light integration** may lengthen exposure and reduce actual FPS;
- **Maintain requested frame rate** caps exposure near one frame interval and
  may raise gain or leave the frame underexposed;
- the displayed current exposure/gain are camera-reported values;
- manual values are applied only when the corresponding automatic control is
  disabled.

## Select a target

The default live selection mode is **Click any image feature**. Click a distinct,
high-contrast point. The selected target appears with a green box, object ID and
centroid cross.

Threshold-object mode instead chooses among detected bright/dark contours. Its
threshold, polarity, minimum area and candidate count are adjustable.

Use **Clear Target** to remove the current lock and stop optical correction while
leaving the motor link available.

## Camera orientation

Mirror/flip controls transform the preview and the image used by tracking. Apply
them before learning a camera-to-mount mapping. Changing image orientation clears
the current lock because the target coordinates have changed.

Jog-button reversal is separate. It changes only the human meaning of the
Left/Right or Up/Down buttons and does not alter the image, mapping or tracking
math.

## Manual pointing

Select a Celestron slew level from 1 through 9, then press and hold a direction
button while watching the live image. Release to Stop. The encoder readouts update
asynchronously and confirm whether motion occurred.

Manual jogging is independent of optical tracking. Starting a manual jog stops
optical correction first so two command sources do not compete.

## Learn the camera-to-mount mapping

Learning measures how each physical mount axis moves pixels in the current camera
orientation. It supports rotated cameras because each axis measurement includes
both image X and Y components.

1. Lock a stable, distinctive feature.
2. Confirm fresh encoder feedback.
3. Leave **Freeze exposure during training** enabled unless deliberately testing
   changing illumination.
4. Choose **Learn Azimuth**, **Learn Elevation**, or **Learn Both**.
5. Confirm the bounded movement prompt.

Each successful axis is saved independently. A failure on the other axis does
not erase it. **Abort active axis** sends Stop and retains completed axes.

Directional backlash values are learning priors in degrees. They do not write
the mount firmware's native 0–99 anti-backlash settings.

## Start and stop tracking

When a live target, fresh encoders and usable mapping are present, press **Start
Tracking**. The controller sends bounded corrections toward the aim point.

- **Stop Tracking** pauses optical correction but retains the target and warm
  motor link.
- **Clear Target** removes the selected lock.
- A bright red **Emergency Stop** means the dashboard has a live motor link and fresh encoder feedback. Maroon **Emergency Stop · Link unconfirmed** still accepts a Stop request. If the dashboard itself is disconnected, use the mount controls.
- **Emergency Stop** cancels learning/tracking/manual motion, clears queued
  targets and requests redundant Stops on both axes.

For stationary targets, capture braking holds near center to prevent an extra
coarse step. Vector mode releases that hold while there is measured drift.
Motion below the short-window jitter threshold can still accumulate before
the mount responds. Continuous native-rate guiding and longer celestial arc
fits remain development items.

### When a precision correction appears to stall

Compare the distance to the aim point with the configured jitter radius. **Awaiting encoder motion** means an axis has a continuing correction and three seconds of fresh, stationary encoder readings. Once the gears are engaged, **awaiting optical progress** means the encoder has moved but the calibrated image error on that axis has not decreased beyond jitter. The controller increases the request toward the remaining calibrated distance over three seconds.

For persistent errors within 0.05° on an axis, the controller can gradually extend the finite destination by up to 0.020° at 0.0025°/s. This experimental allowance comes from the stopping offset seen on the test mount. Reversal, a feedback gap, target reselection, or optical improvement of at least one jitter radius and 15% resets the allowance. The configured slew cap and image-space step limit still apply. Optical distance determines whether the centroid has reached the ring.

## Recover the telescope link

The Bridge panel separates process health, dashboard-client state, upstream AUX
replies and encoder freshness.

Press **Recover Telescope Link** when automatic recovery does not complete. The
dashboard first reconnects only its client when the Bridge reports a healthy
upstream. If the persistent Bridge reports the telescope as Connecting or
Unreachable, leave the Bridge running: it continues bounded upstream retries
and publishes the endpoint, last error and retry state on management port 3000.
A Bridge service restart is reserved for a management process that is actually
absent, not an offline telescope endpoint.

A previously working connection can keep accepting TCP writes while both
encoders fall silent. After 30 seconds of repeated unanswered position reads
on both axes, the supervised Bridge closes that upstream socket and reconnects
to the saved endpoint. On Linux it also bounds unacknowledged TCP writes to
30 seconds. The dashboard's 10-second stale notice is a separate timer.

If retries continue, open **Select telescope**, run module discovery, compare
the reported identity and address with the active profile, and select the
matching endpoint. Check for another app connected directly to the adapter
and verify power and Wi-Fi association if discovery also fails. Recovery is
confirmed when both encoder ages refresh and the dashboard data link is live.

The dashboard controls one selected telescope at a time. The selector manages
named endpoints through the companion app and supports legacy WiFly and direct
AUX profiles. Choose the profile for the physical mount and camera in use.

## Test Mode

Test Mode contains reusable non-optical or synthetic checks:

- moving threshold objects and blink/dropout behavior;
- a textured moving Moon for feature-lock testing;
- Hybrid Camera Test, which keeps the real camera alive while motors follow a
  synthetic target;
- Transfer Function mode for known encoder-to-pixel plant testing;
- simulated visual-lock training without physical motion.

These modes are for diagnosis and development. Confirm whether motor output is
enabled before assuming a test is simulation-only.

## Telemetry and logs

The tracking-error graphs show optical pixel error, static jitter and encoder
following error. Use the window selector to change the displayed history.

The active verbose audit log path is reported by `/api/status`. Start optional
telemetry recording when a run needs synchronized data for regression or tuning.

## Before a physical run

- Confirm mechanical clearance and cable freedom.
- Confirm the intended camera/orientation/profile.
- Verify both encoders are fresh.
- Begin with bounded motion and an operator present.
- Keep Emergency Stop accessible.
- Do not treat a software-test pass as unattended hardware acceptance.

### Elevation Learn stages

During feature-based learning, encoder returns keep the originally selected image patch. An encoder return can leave an optical offset. If a candidate jumps while the original texture still matches at the previous position, the learner checks scene motion before accepting the displacement. Rejected jumps appear in the audit log as `learning_feature_jump_rejected`.

The learner uses the capture timestamp to exclude images taken before a probe stopped. If a sample times out, the message identifies the phase and reports the missing lock, exposure mismatch or number of centroid samples that met the spread limit. Final return uses fresh encoder readings from both axes. A new optical sample is required when the next probe needs a baseline. A successful directional backlash measurement supplies both seeds for that axis on the next run. Verify candidates leave the saved seeds intact.

Elevation Learn takes up slack at the selected maximum slew level and stops early when the feature shows coherent movement above its standing jitter. A shorter probe on the same gear face measures the two image components of elevation motion. The dashboard saves that axis before measuring backlash on Learn. The checked **Measure positive and negative backlash on selected axes** option runs a pair of reversals on each selected axis during Learn or Verify. Clear it for a shorter direction-only check. Advanced Fine Tune uses its existing multi-trial fitter. Verify retains the saved profile and reports the direction difference in degrees and the image scale change in percent. It reverses once in each direction, measures the settled image displacement along the calibrated direction, and subtracts that optical travel from signed encoder travel. The two results are single-pass estimates for this setup. A failed reversal leaves the saved direction available and the backlash values labeled as priors. See the run message for return and validation status. Older profiles keep their original provenance until a new elevation measurement succeeds.

Open the tracking settings for precision and the starting-direction gesture. With the gesture enabled, drag the purple box to indicate the initial direction. Manual pointing, orientation, preview settings, recording and detailed Bridge diagnostics are available in expandable panels. The top link status shows the recovery action while the Bridge attempts reconnection.

Each axis lists its capture resolution and recorded slew ceiling. Older records may omit the ceiling. Signed target speeds use AZ and EL coordinates. The total is their geometric magnitude. Waiting for usable observations leaves the fields blank. Jog readouts show encoder speed separately.

## Recording and secondary cameras

Open **Settings → Exposure and gain → Still image and color**. **Camera feed** selects the running device to adjust or photograph. The role can be active, acquisition or recording. Assign roles under **Camera selection**. Either telescope can carry either camera.

- **Save current frame (PNG)** downloads a fresh frame at the capture resolution. **Take timed still** requests a single exposure when the backend supports it, then restores live capture. Enter seconds or select **Use maximum** for the current mode. The download reports the exposure returned by the camera. A timed exposure on the active tracking camera requires tracking and learning to be stopped. A secondary camera can expose independently.
- A color stream with driver white-balance controls offers **Auto white balance** and **Lock current white balance**. Lock holds the current red and blue gains. Manual color gains and saturation appear when the driver exposes them. Select **Auto white balance** to resume automatic gain balancing. The monochrome ASI120MM Mini offers still capture without color controls.
- The **Lens shading** menu offers **No correction**, **Base correction** (the camera factory tuning), and **Apply flat field correction (profile name)** for each installed telescope flat. Changing the selection reopens that camera. The choice is saved for its sensor and telescope profile. Compare on the same evenly lit field with fixed white balance and exposure. See [Offline flat-field calibration](FLAT-FIELD-CALIBRATION.md) for raw capture, profile generation and installation.
- On the installed OV5647, the driver advertised 4.600499 s at 640×480 and 3.066985 s at 2592×1944. A 640×480 PNG captured through the dashboard reported 4.600232 s. The full-resolution figure is the queried limit. The ZWO driver reported a 2000 s upper limit and delivered a 0.100 s still as the acquisition camera.
- The Pi 5 also ran the cameras with their roles reversed. The OV5647 delivered a 0.199985 s color exposure as the acquisition camera, the ZWO delivered a 0.050 s monochrome exposure as the active camera, and both live frame counters advanced afterward.

For a display-only live view, open port 8010 at the same host as the dashboard. The viewer uses the active camera and requests frames from `/ws/preview` on port 8000. The dashboard and viewer show the Pi OV5647 in color and the monochrome ZWO ASI120MM Mini in grayscale. Tracking and focus scoring use grayscale in both cases. Preview orientation and the image curve apply to the display. Camera settings and telescope controls are available in the dashboard.

Primary tracking, acquisition and recording can run on different cameras. Each active device has its own acquisition ring. Select the device and mode, choose an acquisition or recording role, then use **Secondary camera → Start selected role**. External recorders can also consume the tracking camera’s existing ring.

Read `/api/camera/acquisition.pnm?role=active&frames=30` to collect 30 lossless frames from the selected camera. Use `role=acquisition` or `role=recording` for a secondary camera. Omit the frame limit for continuous output. Mono frames use PGM and color frames use PPM. Each header includes the source sequence, monotonic acquisition timestamp in nanoseconds and the count skipped since the last frame. Consumers start on a fresh frame. A stream ends when its camera session or format changes. Reopen it to follow the new session.

For a monochrome stream, this example records on the machine running FFmpeg. Set the input rate to the desired playback rate. For color use `ppm` as the input codec. Preserve source timestamps separately for timing analysis.

```sh
ffmpeg -f image2pipe -framerate 15 -c:v pgm -i 'http://PI_ADDRESS:8000/api/camera/acquisition.pnm?role=active&frames=30' -c:v ffv1 capture.mkv
```

**Select telescope** opens the saved routes from the companion control software. Select an existing scope or discover and save a local endpoint. Finish any active jog, tracking or learning operation before applying a different scope. Both services reload. Check the two encoder ages before starting tracking on the new scope. If replies stop on both axes, leave the Bridge running while it retries. The supervised Bridge reopens the telescope socket after 30 seconds of repeated unanswered reads from both axes, or when TCP times out with unacknowledged data. If retries continue, search for the module in **Select telescope** and compare the detected address with the active profile.

Under **Select telescope**, review the active Bridge and encoder ages, search for modules, or edit a named telescope profile. Discovery uses the same identification rules as the Bridge desktop application. If DHCP moves a module whose MAC is saved, **Use module in profile** fills the existing profile with its new IP. Save changes and apply to reconnect. Select **Celestron module · direct AUX** for a modern native AUX-over-TCP endpoint, including a compatible ESP32. The same Bridge supervises the connection. Use **SkyQLink · legacy WiFly** for the RN-171. Save an edited active endpoint, then apply it when ready to reconnect. Under **Persistent telescope connection and polling**, enable **Persistent telescope connection** to use the legacy Bridge’s idle heartbeat. The Pi default is on with a two-second quiet interval. Normal traffic postpones the heartbeat and the Bridge reuses pending queries. Position polling is independently configurable and defaults to off. Apply and wait for confirmation from the running Bridge. Encoder ages measure time since each axis last replied and can exceed the idle interval.

Precision Track uses the selected jitter tolerance as a radius around the aim point in camera pixels. A 3 px setting means a persistent filtered centroid 4 px away calls for a correction. The live readout shows the current measured distance alongside that radius. A green box confirms feature identity, and a cyan encoder marker is a relative mount reference.

Precision Track uses finite fast GoTo for acquisition. It selects slow GoTo when the filtered image error is within four jitter radii and the calibrated mount error is at most 0.20°. It resumes fast GoTo outside six jitter radii or above 0.25°. With a 3 px jitter radius this gives a 12 px entry and an 18 px exit. The capture tolerance remains 3 px. The hardware-loop API exposes the selected command as `current_target.slow_goto`.

Coordinated vector tracking applies the minimum target-change threshold to the length of the two-axis change. When the vector advances, the dashboard sends each changed encoder target in the same socket write, including a small change on the shorter axis. A new vector can be sent at the first eligible opportunity after an idle interval. The dispatch rate still limits writes. Encoder polls follow motor dispatch and replies are processed asynchronously. The mount follows finite positions between updates, so the encoder and optical traces are needed to judge physical smoothness.

On a reversal, take-up starts with a small finite probe. Successive fresh encoder replies showing a stationary axis allow the next increment to use the selected rate ceiling, up to 0.02° per increment and one quarter of estimated remaining slack. Tracking applies its normal field-of-view and acceleration limits to the resulting target. Encoder and optical feedback indicate whether engagement followed.
