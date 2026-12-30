# Dashboard sections in display order. Each section has stable ids:
#   #rep_<key>          content (Static)
#   #rep_sec_<key>      Collapsible
#   #rep_refresh_<key}  ⟳ button
#   #rep_hint_<key>     "last updated" label
# Section editing will later be built on these ids and on the
# _render_<key> methods.
# The console (#rep_sec_console) is interactive and is NOT part of SECTIONS —
# no ⟳/Refresh all, but a Clear button in the bar.
SECTIONS = ["status", "telemetry", "radio", "acl", "regions", "neighbors", "owner"]

# Sections that are NOT loaded automatically by "Refresh all" (and not on
# page load). Their tables are rendered with empty placeholder rows instead,
# so individual values can be fetched manually, one row at a time.
MANUAL_SECTIONS = {"radio"}

# Two-column layout: main sections to the left, neighbors and owner info to the right.
# The column split only affects layout — SECTIONS (load order) is unchanged.
LEFT_SECTIONS = ["status", "telemetry", "radio", "acl", "regions"]
RIGHT_SECTIONS = ["neighbors", "owner"]

SECTION_TITLES = {
    "status": "Telemetry",
    "telemetry": "LPP Sensors",
    "radio": "Radio settings",
    "acl": "ACL",
    "regions": "Regions",
    "neighbors": "Neighbors",
    "owner": "Owner info",
}

# ACL role byte from LOGIN_SUCCESS ("acl_permissions" on newer firmware):
# the two lowest bits = role (PERM_ACL_GUEST/READ_ONLY/READWRITE/ADMIN in
# firmware). The legacy "permissions" byte is only a 0/1 is_admin flag.
PERM_ROLES = {0: "Guest", 1: "Read-only", 2: "Read/Write", 3: "Admin"}

# Remote CLI commands whose output is read into the "Radio settings"
# section. The companion protocol has no readback for radio settings,
# so the values are fetched one at a time over the repeater's CLI —
# like the quick commands below, except the replies are shown as
# labelled lines in the section instead of being logged to the console.
#
# To add a setting, append a (label, command) tuple here; the reply is
# rendered as one line ("label: reply"). A timeout shows "no response".
RADIO_CLI_COMMANDS = [
    ("Radio", "get radio"),
    ("Latitude", "get lat"),
    ("Longitude", "get lon"),
    ("TX power", "get tx"),
    ("RX gain", "get radio.rxgain"),
    ("FEM RX gain", "get radio.fem.rxgain"),
    ("FEM TX gain", "get radio.fem.txgain"),
    ("Duty cycle", "get dutycycle"),
    ("Powersaving", "powersaving"),
]

# Quick console commands — buttons in the "Quick commands" section of the
# repeater dashboard, right above the console. Clicking a button sends the
# command to the repeater's CLI; the reply is logged in the console
# transcript like any other command.
#
# To add your own button, append a (label, command) tuple here. The
# command string is sent as-is; "{epoch}" is replaced with the current
# epoch seconds when the button is clicked (that's how "time" gets its
# argument). Buttons are laid out in rows of QUICK_ROWS_PER_ROW.
QUICK_COMMANDS = [
    ("Advert", "advert"),
    ("Advert zero-hop", "advert.zerohop"),
    ("Reboot", "reboot"),
    ("Start OTA", "start ota"),
    ("Discover neighbors", "discover.neighbors"),
    ("Time", "time {epoch}"),
]

QUICK_ROWS_PER_ROW = 3
