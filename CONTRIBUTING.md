# Contributing to Celestron Telescope Optical Tracking Control

## Report a problem or suggest a change

Use the [issue templates](https://github.com/mjklopfer/telescope-optical-tracking-control/issues/new/choose) for bugs and feature requests. Include the operating system, camera model and backend, resolution, frame rate, tracking method and aim. Say whether you used Test Mode or a live mount. Remove credentials, private observing locations and unrelated network traffic from logs or screenshots. For a security concern, use the [private reporting instructions](SECURITY.md).

## Test a change

Install the dashboard in a virtual environment with `python -m pip install -e .`. For desktop camera processing, install `python -m pip install -e '.[desktop-vision]'`. Run `python -m unittest discover` from the checkout. Use Test Mode to reproduce tracking changes with a synthetic target. See the [README](README.md) for setup and the [user guide](docs/USER-GUIDE.md) for operating instructions.

In your pull request, describe the user-visible change and the checks you ran. For hardware results, identify the equipment and what you observed. Simulator results and physical mount results should each be identifiable.

## Licensing and conduct

Original contributions use the [MIT License](LICENSE). Third-party materials retain their own terms. Link to vendor firmware, SDKs and manuals when referencing them. The [code of conduct](CODE_OF_CONDUCT.md) applies to project discussions and contributions.
