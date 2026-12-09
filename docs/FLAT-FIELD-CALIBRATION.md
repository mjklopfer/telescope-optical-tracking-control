# Make a telescope flat-field profile outside the dashboard

Use this workflow for a color Raspberry Pi CSI camera running Picamera2 with switchable lens shading. The profile belongs to a particular sensor, telescope optical train and ISP. The dashboard selects installed profiles. Capture and fitting are separate operations.

## 1. Identify the sensor and prepare a neutral field

On the Pi, run:

```sh
rpicam-hello --list-cameras
/usr/bin/python3 -c 'from picamera2 import Picamera2; print(Picamera2.global_camera_info())'
```

Record the exact libcamera **Id**, **Model**, camera number and full sensor mode. The Pi 5 normally uses a `pisp` tuning file. Earlier Pi models may use `vc4`. Copy the matching installed JSON (for example `/usr/share/libcamera/ipa/rpi/pisp/ov5647.json`) into the calibration workspace as `stock.json`. Retain the system original.

Keep the optics, filters, camera rotation and focus in their imaging configuration. Cover the aperture with a clean, evenly illuminated neutral diffuser or use a neutral flat panel. A blue sky frame can show a residual gradient but makes a poor neutral reference. Record the illuminant color temperature, or label a camera-derived estimate as such. For daylight operation, add a neutral daylight-lit set alongside any warm-light set. Keep the telescope pointed away from the Sun.

## 2. Capture raw training and validation frames

Release the CSI camera from the dashboard before standalone capture. One way is to stop tracking, select another available camera as the active feed and stop the CSI secondary feed if necessary. Restore the previous roles afterward.

Here is an example for a full-frame OV5647 on camera 0, using an illustrative 5000 K light and 30 ms exposure. Substitute the measured or estimated illuminant, sensor mode, exposure and gain. With the diffuser in place, adjust the exposure until the raw Bayer channels have good signal above black and no clipped highlights. Keep exposure and analogue gain fixed within a set.

```sh
mkdir -p training validation
for n in 1 2 3 4; do
  dir=training
  if [ "$n" = 4 ]; then dir=validation; fi
  rpicam-still --camera 0 --mode 2592:1944:10 --raw --nopreview \
    --shutter 30000 --gain 1 --metadata "$dir/alsc_5000k_$n.meta.json" \
    -o "$dir/alsc_5000k_$n.jpg"
done
```

Each capture produces a preview and a companion DNG. Keep original DNGs and metadata. CTT reads `alsc_<temperature>k_<number>.dng` files directly inside the training directory. Keep the validation DNG outside it. Check that DNG exposure metadata agrees with the camera sidecar. On this OV5647, Picamera2 wrote an invalid 1/0 exposure tag for a 1.517 s exposure. We corrected the tag in working copies using the measured exposure.

A fixed dust shadow can bias a shading fit. In the December 7 test, the patch around (1960, 1192) was about 16-17% dimmer in every channel on the 2592 x 1944 sensor. For that run we interpolated a 40-pixel-radius patch independently in each Bayer plane from a surrounding 48-88 pixel annulus in the three training copies. The offline build script uses the DNGs as supplied. Recheck the dust location before masking another dataset. Preserve the held-out frame unchanged.

## 3. Fit and package the profile

On the Pi or a workstation, use a separate Python environment with Raspberry Pi CTT installed (tested with `rpi-ctt==1.4.0` on Python 3.12). From the repository root:

```sh
python -m pip install rpi-ctt==1.4.0
python tools/flat_field.py build --input training --stock stock.json \
  --sensor-id 'EXACT Id FROM CAMERA INVENTORY' --model ov5647 \
  --id ov5647-daylight --name 'OV5647 telescope daylight' --output daylight-package
```

The script runs CTT ALSC-only against a temporary copy of the base tuning. It writes two files into the output directory. The `*.tuning.json` file contains the fit. The `*.profile.json` manifest contains the menu name, stable profile ID, sensor ID, model, ISP target and SHA-256 of the tuning file. Use a distinct ID for each independently selectable calibration. To rename a profile, edit the manifest's `name` and reinstall it with the same ID. The filename of the tuning data is derived from its contents.

## 4. Install, select and verify

Copy the whole package directory to the Pi. From the deployed repository run:

```sh
python3 tools/flat_field.py install daylight-package/ov5647-daylight.profile.json \
  --data-dir "$HOME/.telescope-optical-tracking-control"
```

Use the dashboard's configured data directory if overridden. For a separate selected telescope profile, pass its `telescopes/<profile-id>` subdirectory. Installation checks the tuning checksum and color-table dimensions and places the package under the registered sensor ID. Both files must be readable by the dashboard service account. Reopen the CSI camera to refresh the list.

In **Settings > Exposure and gain > Still image and color**, choose the camera feed. Under **Lens shading**, select **Apply flat field correction (OV5647 telescope daylight)**. **Base correction** loads the factory tuning and **No correction** turns off lens shading. These choices apply to the processed preview and processed stills. Changing modes reopens the camera. Only profiles matching its sensor ID, model and ISP are offered.

Compare images of the held-out neutral field with exposure, analogue gain and white balance fixed. Verify these in camera metadata after each switch. Compare center and edge red/green and blue/green ratios, and check brightness separately. A ratio close to one for edge divided by center means the channel is spatially uniform relative to green. Check a natural scene afterward. A remaining localized dust shadow calls for pixel-level flat calibration or cleaning; a broad gradient calls for checking the illumination, calibration temperature and optics.

[Raspberry Pi Camera Tuning Tool CLI](https://github.com/raspberrypi/ctt/blob/main/docs/ctt-cli.md)
