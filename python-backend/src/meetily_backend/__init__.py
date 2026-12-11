try:
    # Written by scripts/build-backend.sh from tauri.conf.json, so /health reports the app version.
    from ._build_version import VERSION as __version__
except ImportError:
    __version__ = "0.0.0-dev"
