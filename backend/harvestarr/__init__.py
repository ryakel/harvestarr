import os

# Set in the image when it is released. See docs/releasing.md.
__version__ = os.environ.get("HARVESTARR_VERSION", "0.0.0-dev")
