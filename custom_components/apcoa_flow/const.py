"""Constants of the APCOA FLOW integration."""

from datetime import timedelta

DOMAIN = "apcoa_flow"

CONF_REFRESH_TOKEN = "refresh_token"

UPDATE_INTERVAL = timedelta(minutes=5)

# How far from the given location a car park may lie, in metres.
DEFAULT_RADIUS = 100
