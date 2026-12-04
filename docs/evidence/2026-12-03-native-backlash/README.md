# Native backlash baseline and accessory replies

December 3, 2026, Pacific time. The installed WiFly mount returned azimuth positive/negative **13/13** and elevation **17/17**. A second read after four jogs returned the same four values. Both are same-power-session observations. Native sky tracking mode was unknown. The dashboard used the ZWO 1280×960 paired calibration and its optical tracking output was off.

The [controller report](controller.json) records the first reads and empty write lists. The companion settings client had exclusive access during the read. The live dashboard link recovered and both encoders reported fresh afterward.

The [jog samples](jog.json) cover level 5, positive and negative on both axes, using the dashboard’s bounded manual jog and Stop. Peak sampled distance from the starting encoders was 0.05193° on azimuth and 0.05654° on elevation. Those short movements were smaller than the profile’s directional backlash estimates. They do not establish how much slack native compensation removes.

The camera lock expired before the finite GoTo trial. Both encoders held after the dashboard jogs. At 5:45:59 PM the Bridge observed rate-9 motion from AUX source 0x0D (hand-controller address). Our four nonzero requests were level 5 from source 0x20. Later encoder positions were outside the original ±0.25° test area. The GoTo preflight issued no command. [Selected Bridge packets](wire.json) preserve UTC, wire direction and packet data.

The [AUX endpoint survey](endpoints.json) used the companion’s destination-specific read allowlist and one request at a time. Both motor controllers replied to the version query with 05 18 (5.24), and hand-controller address 0x0D returned 05 22 08 11. Both axes also returned position, both backlash settings, autoguide rate and GoTo approach. Main board 0x01, legacy hand-controller address 0x04, focuser, GPS, RTC, Wi-Fi AUX address, battery, charger and light gave no version reply during this pass. GPS and RTC gave no date reply either. Module presence and power-cycle persistence remain unverified. A silent Wi-Fi AUX address is compatible with a functioning WiFly network connection.
