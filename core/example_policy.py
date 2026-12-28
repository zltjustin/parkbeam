"""Illustrative limits for the isolated ParkBeam examples. Times are seconds."""
AUTO_INTERVAL = 10
SYNC_FRESH = 360
SNAPSHOT_FRESH = 120
MONITOR_FRESH = 720
GIB = 1024**3
RESERVE = 4 * GIB
BUDGET = 8 * GIB
WARNING = 6 * GIB
POINT_LIMIT = 7 * GIB
EVENT_LIMIT = 6 * GIB
DAILY_POINTS, WEEKLY_POINTS, VERSIONS = 5, 3, 12
PENDING_MINUTES = 45
DAILY_MINUTES = 28 * 60
# Values are (maximum age in days, maximum number of rows).
PUBLICATION_LIMITS = {"published":(14,10000), "publish_errors":(14,1000), "publish_actions":(45,500)}
