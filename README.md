# Project Finder

The all-projects successor to Map Finder: scan your local network
and list **every** project device on it — IP address, type, health
flags and details — each with a link to its admin page. For
maintenance: find everything again after DHCP moves it around, and
see at a glance which devices have an update waiting.

Recognizes all nine kinds:

- **LS Lite Micro** (ESP32-S3) — via its `/api/status`
- **LiveSectional Lite** (Pi) — via its `/api/status`
- **LiveSectional (original)** (Pi, best effort — it has no status API)
- **LED Ticker** (ESP32-S3) — via its `/api/status`: feeds up/down,
  night mode, NWS alerts active, update waiting
- **metar-micro** (ESP32-S3) — via its admin page; update state read
  from the page
- **Painter Clock** (ESP32-S3) — via its admin page; update state
  read from the page
- **Visual Logbook** (Pi, port 8080) — via its admin page; planes
  count and update state read from the page
- **LEDWALL** (Pi, port 5000) — via its `/api/status`
  (`"device": "ledwall"`): region, module, stations reporting
- **TV Messenger** (Pi, port 8080) — via its `/api/status`
  (`"device": "tv-messenger"`): ntfy on/off, version, message
  showing

## Run it

Needs any Python 3 (standard library only, nothing to install).

- **Windows:** double-click `start-project-finder.bat`, or run
  `py project_finder.py` in a command prompt.
- **Mac/Linux:** `python3 project_finder.py`

Your browser opens at http://127.0.0.1:8766/ and the first scan
runs automatically. (8766, not Map Finder's 8765 — both tools can
run at once.) A full /24 scan takes a few seconds. Leave the
console window open while you use the page; Ctrl+C (or closing
it) stops it.

## Host it on the LEDWALL Pi (the house copy)

The finder lives on the LEDWALL Pi as a service, so there is one
copy of the code and every device at the house can open the page:

    cd /home/pi && git clone https://github.com/markyharris/project-finder.git
    sudo cp /home/pi/project-finder/systemd/project-finder.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now project-finder

Then open http://192.168.87.227:8766/ from anything on the house
network (or http://100.107.32.21:8766/ over Tailscale). The scan
still runs from inside the house — that part cannot move to the
cloud; only the viewing can.

The bottom of the page carries the updater: it checks this repo
for a newer commit, flags it, and **Update now** pulls, verifies
the pull landed, and restarts the service. (A loose copy of the
file, like the old Chromebook one, shows a note instead — no
checkout, no updater.)

## Notes

- Run it on a computer connected to the same network as the
  devices. A device that is powered off, asleep, or on a
  **different network** will not appear — the Visual Logbook at
  Brenda's, for instance, only shows when the finder runs on her
  network. Run it per house.
- The subnet is pinned by the included `project_finder.json`
  (`192.168.87.0/24`) — auto-detection picks the wrong network on
  a Chromebook, whose Linux container reports a virtual 100.x
  address instead of the real LAN. Edit that file's list to change
  it, or delete the file to go back to auto-detection (a
  `map_finder.json` beside the script is also honoured). A
  `--subnet` argument overrides both. Typing a different subnet
  into the page's box also works, and the page remembers it in
  that browser for next time.
- The page auto-refreshes every 5 minutes (checkbox) so a device
  that comes or goes shows up without babysitting.
- Each port probe tries twice: a Wi-Fi device with power saving
  still on can sleep through the first connection attempt (the
  TV Messenger's Pi answered its first ping in 610 ms, the rest
  in 5–25 ms, and a single short probe missed it entirely).
  Turning power saving off on the device is still the real fix;
  the retry is a safety net.
- It only probes the project ports on your own subnet (80 for the
  ESP32-S3 devices, 5000 for the Pi maps, 8080 for the Visual
  Logbook) and serves its page on 127.0.0.1 — nothing is exposed
  to the internet, and nothing leaves your network.
- Names come from each device where it provides one: the
  `map_name` on the Micro and Lite admin pages. Devices without a
  name of their own are listed under their type.
- Map Finder still works exactly as before — this is a separate
  tool, not a replacement that changes it.

`test_project_finder.py` is the desktop test suite: a fake network
modelled on the real devices' payloads and admin pages verifies
that every kind is recognized (and that a random router page is
not). Run it with `python3 test_project_finder.py`.
