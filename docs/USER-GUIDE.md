# Telescope Optical Tracking Control — operator guide

This guide covers normal use of the optical dashboard. It assumes the companion
Celestron Control Bridge is installed and configured for the mount.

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

1. Press **Refresh camera list**.
2. Select the camera, role, resolution and requested frame rate.
3. Press **Use selected camera as live camera**.

Changing a dropdown does not switch the feed by itself. **Recover active camera**
reopens the camera already in use; it does not apply a staged dropdown choice.

Camera controls are populated from the selected backend. Unsupported controls
are shown as unavailable rather than borrowing values from another camera.

On Raspberry Pi OS Buster, `picamera:0` provides CSI-camera compatibility through
the established `picamera`/MMAL stack. It remains an equal selectable backend
alongside ZWO and USB/UVC cameras; selecting it does not remove or replace those
camera families.

## Exposure and gain

Automatic exposure/gain can be used for acquisition. When a target is locked,
the default target-lock exposure hold temporarily freezes the active exposure
values so a brightness transient does not move the centroid.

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
- **Emergency Stop** cancels learning/tracking/manual motion, clears queued
  targets and requests redundant Stops on both axes.

The current capture brake holds an axis near center to prevent one extra coarse
position step. It is intended for static interception. Slowly moving astronomical
or terrestrial targets are not yet guaranteed smooth continuous following; the
observed-vector/native-rate controller remains active development work.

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

If the telescope accepts TCP but returns no firmware/encoder replies, the fault
is upstream of the dashboard. Disconnect competing telescope clients, confirm
telescope/AUX power and network association, then retry. A telescope power cycle
may be required for the legacy Wi-Fi adapter.

The current dashboard controls one configured telescope. A discovery-backed
scope/profile popup for legacy SkyQLink, modern Celestron Wi-Fi, future USB/AUX
or ESP32 bridges, and multiple named scopes is planned but not yet implemented.
Do not apply one mount/camera mapping profile to another physical telescope.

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
