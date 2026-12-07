"""Constants for the Gabb Wireless integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "gabb_wireless"

# Keep in step with manifest.json; a test enforces it.
VERSION = "1.0.0"

CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 300
MIN_SCAN_INTERVAL = 60

# The list of lines changes rarely; location reports are read every poll.
LINES_REFRESH_INTERVAL = timedelta(hours=1)

# A device has to be missing from this many consecutive location responses
# before its entities go unavailable. Until then its last report is kept.
MISSING_THRESHOLD = 3

# A device counts as online while its last location report is newer than this.
ONLINE_MAX_AGE = timedelta(minutes=45)
