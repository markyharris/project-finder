#!/usr/bin/env python3
"""
Project Finder - scan your local network for all of your projects.

The all-projects successor to Map Finder. It sweeps your LAN, probes
every address that answers on the project ports (80 for the ESP32-S3
devices, 5000 for the Pi maps, 8080 for the Visual Logbook), and
recognizes each device by its fingerprint:

  * LS Lite Micro (ESP32-S3)     - /api/status JSON with an "offline" field
  * LiveSectional Lite (Pi)      - /api/status JSON with stations, no "offline"
  * LiveSectional original (Pi)  - no /api/status; recognized by its page
  * LED Ticker (ESP32-S3)        - /api/status JSON with "wow_wipe"/"zip_code"
  * metar-micro (ESP32-S3)       - admin page titled "metar-micro admin"
  * Painter Clock (ESP32-S3)     - admin page titled "Painter Clock"
  * Visual Logbook (Pi)          - port 8080, page titled "Visual Logbook"
  * LEDWALL (Pi, big map v2)     - /api/status JSON with "device": "ledwall"
  * TV Messenger (Pi)            - port 8080, /api/status "device": "tv-messenger"
  * Runway Light (ESP32)         - /api/status JSON with "device": "runway-light"
  * Bible Clock (Pi)             - port 5000, /api/status "device": "bible-clock"
  * VestaMETAR (Pi)              - port 5000, /api/status "device": "vestametar"

For each device it shows the name (where the device provides one),
IP address, type, health flags (update available; feeds down; the
Micro's "Board Not Running" state) and details, each with a link to
its admin page - which is the real point: DHCP moves these things
around, and this finds them again for maintenance.

Run it on any computer on the same network as the devices:

    python project_finder.py

It serves a page at http://127.0.0.1:8766/ and opens your browser.
Leave the window running while you use the page; Ctrl+C stops it.
Only Python 3 (standard library) is needed - no installs. (Port
8766, not Map Finder's 8765, so both can run at once.)

The page also carries pinned links: pages the scan cannot discover
because they live behind another router or speak no /api/status
(the shop thermostats' combined page, hosted on the LEDWALL Pi, is
the built-in one). An "extra_links" list in project_finder.json -
[{"name": ..., "url": ..., "note": ...}] - replaces the built-ins.

Hosted from a git checkout (the LEDWALL Pi's clone), the bottom of
the page carries an updater in the house pattern: it checks GitHub
for a newer commit, flags it, and Update now pulls, verifies the
pull landed, and restarts the finder service. A loose copy of the
file has no updater - the section says so instead.

Which subnet gets scanned, in priority order:
  1. --subnet 192.168.87.0/24 on the command line,
  2. a project_finder.json file beside this script: {"subnets": [...]},
  3. a map_finder.json beside this script (the older tool's config),
  4. auto-detection from this machine's own LAN address.
Auto-detection fails on machines whose visible address isn't the real
LAN - a Chromebook's Linux container, for instance, reports its
virtual 100.x address - which is what the config file is for. The
page also remembers the last subnet you typed, in the browser.

Nothing here talks to the internet. The scan touches ports 80, 5000
and 8080 of addresses on your own subnet(s) only. The page is served
on 127.0.0.1 by default, so only the machine running it can see it;
pass --host 0.0.0.0 to host it on a Pi instead, and any device on
the network can open the one page (the scan still runs from inside
that network - a cloud host could never reach these addresses).
A device that is powered off, asleep, or on a different network
will not appear - run the finder on each network (house) where
devices live.
"""

import argparse
import concurrent.futures
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- config

PAGE_PORT = 8766          # the finder page's own port (Map Finder: 8765)
DEVICE_PORTS = (80, 5000, 8080)
CONNECT_TIMEOUT = 0.6     # seconds; is anything listening on the port?
HTTP_TIMEOUT = 2.5        # seconds; for the /api/status and / reads
WORKERS = 64              # parallel probes (a /24 scans in seconds)
CACHE_SECONDS = 20        # /api/scan reuses a scan younger than this
UPDATE_CACHE_SECONDS = 600  # /api/update re-checks GitHub at most this often

TYPE_ORDER = {"LS Lite Micro": 0, "LiveSectional Lite": 1,
              "LiveSectional (original)": 2, "LED Ticker": 3,
              "metar-micro": 4, "Painter Clock": 5, "Visual Logbook": 6,
              "LEDWALL": 7, "TV Messenger": 8, "Runway Light": 9,
              "Bible Clock": 10, "VestaMETAR": 11}

# ---------------------------------------------------------------- state

_cache = {"when": 0.0, "key": None, "result": None}
_cache_lock = threading.Lock()

# ---------------------------------------------------------------- network helpers

def primary_lan_ip():
    """This machine's main LAN address (UDP-connect trick; sends nothing)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None


CLI_SUBNETS = []          # filled by main() from --subnet, if given


def _read_config(filename):
    """Parsed JSON of a config file beside this script ({} if none)."""
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            filename)
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _subnets_from_config(filename):
    data = _read_config(filename)
    return [str(n).strip() for n in data.get("subnets", [])
            if str(n).strip()]


def load_config_subnets():
    """Subnets pinned in project_finder.json (or map_finder.json)."""
    return (_subnets_from_config("project_finder.json")
            or _subnets_from_config("map_finder.json"))


# Pinned links are pages the finder cannot discover by scanning -
# things that live behind another router (the shop thermostats sit
# behind the shop router's NAT) or that speak no /api/status. They
# are listed on the page as-is; the finder does not probe them.
DEFAULT_EXTRA_LINKS = [
    {"name": "Shop Thermostats (both zones)",
     "url": "http://192.168.87.227:8090/",
     "note": "Combined heat / Preheat page for both shop zones, "
             "hosted on the LEDWALL Pi."},
]


def _links_from_config(filename):
    links = []
    for item in _read_config(filename).get("extra_links", []):
        if isinstance(item, dict) and item.get("name") \
                and item.get("url"):
            links.append({"name": str(item["name"]),
                          "url": str(item["url"]),
                          "note": str(item.get("note", ""))})
    return links


def load_extra_links():
    """Pinned links from project_finder.json's "extra_links" list.

    A config list replaces the built-in defaults outright; with no
    list in either config file, the defaults apply.
    """
    return (_links_from_config("project_finder.json")
            or _links_from_config("map_finder.json")
            or [dict(link) for link in DEFAULT_EXTRA_LINKS])


def default_subnets():
    """--subnet beats the config file beats auto-detection."""
    if CLI_SUBNETS:
        return list(CLI_SUBNETS)
    nets = load_config_subnets()
    if nets:
        return nets
    ip = primary_lan_ip()
    if ip:
        return [str(ipaddress.ip_network(ip + "/24", strict=False))]
    return []


def http_get(ip, port, path, timeout):
    """One short HTTP GET. Returns (status, body_text) or (None, '')."""
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"User-Agent": "ProjectFinder/1.0"})
        resp = conn.getresponse()
        body = resp.read(131072).decode("utf-8", "replace")
        return resp.status, body
    except Exception:
        return None, ""
    finally:
        try:
            conn.close()
        except Exception:
            pass


def port_open(ip, port):
    """Two tries. A Wi-Fi device with power saving on can sleep
    through the first SYN - the access point delivers it late, and
    the retry a moment later connects at once, once the radio is
    awake. A single 0.6 s try missed the TV Messenger's Pi that
    way: its first ping reply took 610 ms, the rest 5-25 ms."""
    for attempt in (0, 1):
        try:
            with socket.create_connection((ip, port),
                                          timeout=CONNECT_TIMEOUT):
                return True
        except OSError:
            if attempt == 0:
                time.sleep(0.3)
    return False


def arp_table():
    """Best-effort {ip: mac} from the OS ARP cache (the port probes just
    populated it). Works on Windows, macOS and Linux 'arp -a' output."""
    table = {}
    try:
        out = subprocess.run(["arp", "-a"], capture_output=True, text=True,
                             timeout=10).stdout
    except Exception:
        return table
    for ip, mac in re.findall(
            r"(\d+\.\d+\.\d+\.\d+)\)?\s+(?:at\s+)?"
            r"([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})", out):
        table[ip] = mac.replace("-", ":").lower()
    return table


def reverse_name(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
        return name if name and name != ip else ""
    except Exception:
        return ""

# ---------------------------------------------------------------- device detection

def name_from_title(title, product):
    """Page titles look like 'Garage - LS Lite Micro' or
    'Garage - LiveSectional Lite - Admin'. Peel the product off and
    whatever remains in front is the device's name ('' if unnamed)."""
    t = html.unescape(title or "").strip()
    if t.endswith(" - Admin"):            # Lite: '<name> - LiveSectional Lite - Admin'
        t = t[: -len(" - Admin")].strip()
    if t == product:
        return ""
    if t.endswith(" - " + product):
        t = t[: -len(" - " + product)].strip()
    return "" if t == product else t.strip(" -")


def _page_update_flags(page, info):
    """The page-only devices (metar-micro, Painter Clock, Visual
    Logbook) render their update state into the admin page itself:
    'Update available: N file(s)' / 'UPDATE AVAILABLE (N file(s))',
    and the painter also renders 'Update check failed: ...'."""
    low = page.lower()
    if "update available" in low:
        info["update_available"] = True
        m = re.search(r"update available[:\s]*\(?(\d+)\s*file", low)
        if m:
            info["flags"].append({"cls": "warn",
                                  "text": "update available (%s files)"
                                          % m.group(1)})
            return
    if re.search(r"update check failed", low):
        info["flags"].append({"cls": "warn", "text": "update check failed"})


def probe_host(ip, ports=DEVICE_PORTS):
    """Classify one address. Returns a device dict, the string 'other'
    for a live non-project web device, or None if nothing answers."""
    answered = False
    for port in ports:
        if not port_open(ip, port):
            continue
        answered = True
        result = _probe_port(ip, port)
        if result == "other":
            continue            # not a project on this port; try the next
        if result:
            return result
    return "other" if answered else None


def _probe_port(ip, port):
    url = "http://%s/" % ip if port == 80 else "http://%s:%d/" % (ip, port)
    info = {"ip": ip, "url": url, "type": "", "name": "",
            "hostname": "", "map_on": None, "reporting": None,
            "total": None, "counts": {}, "last_fetch": "",
            "update_available": False, "offline": False,
            "offline_detail": "", "lines": [], "flags": []}

    status_code, body = http_get(ip, port, "/api/status", HTTP_TIMEOUT)
    data = None
    if status_code == 200:
        try:
            data = json.loads(body)
        except ValueError:
            data = None
    if isinstance(data, dict) and "stations_total" in data:
        # ---------------- the maps (Micro and Lite) ----------------
        info["reporting"] = data.get("stations_reporting")
        info["total"] = data.get("stations_total")
        info["counts"] = data.get("counts") or {}
        info["last_fetch"] = data.get("last_fetch_pretty") or ""
        info["map_on"] = data.get("map_on")
        info["update_available"] = bool(data.get("update_available"))
        if "offline" in data:                      # Micro-only field
            info["type"] = "LS Lite Micro"
            info["offline"] = bool(data.get("offline"))
            info["offline_detail"] = data.get("offline_detail") or ""
        else:                                      # Lite has commits_behind
            info["type"] = "LiveSectional Lite"
    elif isinstance(data, dict) and ("wow_wipe" in data
                                     or "zip_code" in data):
        # ---------------- the LED ticker ----------------
        info["type"] = "LED Ticker"
        info["update_available"] = bool(data.get("update_available"))
        if info["update_available"] and data.get("update_files"):
            info["flags"].append(
                {"cls": "warn",
                 "text": "update available (%s files)"
                         % data["update_files"]})
        if data.get("update_failed"):
            info["flags"].append({"cls": "bad", "text": "update failed"})
        if data.get("night_active"):
            info["flags"].append({"cls": "off", "text": "night mode"})
        if data.get("alerts_active"):
            info["flags"].append({"cls": "warn",
                                  "text": "NWS alerts active"})
        feeds = [("METAR", "metar_ok"), ("stocks", "stocks_ok"),
                 ("joke", "joke_ok"), ("quote", "quote_ok"),
                 ("alerts", "alerts_ok"), ("news", "news_ok")]
        down = [label for label, key in feeds if data.get(key) is False]
        if down:
            info["flags"].append({"cls": "warn",
                                  "text": "feeds down: " + ", ".join(down)})
        else:
            info["lines"].append("All feeds OK")
        if data.get("time"):
            info["lines"].append("Sign time " + str(data["time"]))
        if data.get("zip_code"):
            info["lines"].append("Alerts ZIP " + str(data["zip_code"]))
    elif isinstance(data, dict) and data.get("device") == "ledwall":
        # ---------------- LEDWALL (the big LED map, v2) ----------------
        info["type"] = "LEDWALL"
        info["update_available"] = bool(data.get("update_available"))
        if data.get("region"):
            info["lines"].append("Region " + str(data["region"]))
        if data.get("module"):
            info["lines"].append("Module " + str(data["module"]))
        if data.get("stations") is not None:
            info["lines"].append(
                "%s stations reporting" % data["stations"])
        if data.get("dots") is not None:
            info["lines"].append("%s dots on the wall" % data["dots"])
    elif isinstance(data, dict) and data.get("device") == "tv-messenger":
        # ---------------- TV Messenger (Brenda's TV display) ------------
        info["type"] = "TV Messenger"
        info["update_available"] = bool(data.get("update_available"))
        if data.get("showing"):
            info["flags"].append({"cls": "warn", "text": "message showing"})
        info["lines"].append("ntfy " + ("on" if data.get("ntfy")
                                        else "off"))
        if data.get("version"):
            info["lines"].append("v" + str(data["version"]))
    elif isinstance(data, dict) and data.get("device") == "runway-light":
        # ---------------- Runway Light (ESP32 METAR light) --------------
        info["type"] = "Runway Light"
        info["update_available"] = bool(data.get("update_available"))
        if data.get("airport"):
            info["lines"].append("Airport " + str(data["airport"]))
        if data.get("category"):
            info["lines"].append("Showing " + str(data["category"]))
        if data.get("version"):
            info["lines"].append("v" + str(data["version"]))
    elif isinstance(data, dict) and data.get("device") == "bible-clock":
        # ---------------- Bible Clock (Pi verse clock) ------------------
        info["type"] = "Bible Clock"
        info["update_available"] = bool(data.get("update_available"))
        if data.get("verse_source"):
            info["lines"].append("Verses: " + str(data["verse_source"]))
        if data.get("theme"):
            info["lines"].append("Theme: " + str(data["theme"]))
        if data.get("version"):
            info["lines"].append("v" + str(data["version"]))
    elif isinstance(data, dict) and data.get("device") == "vestametar":
        # ---------------- VestaMETAR (Pi Vestaboard display) ------------
        info["type"] = "VestaMETAR"
        info["update_available"] = bool(data.get("update_available"))
        if data.get("name"):
            info["name"] = str(data["name"])
        if data.get("version"):
            info["lines"].append("v" + str(data["version"]))

    # The admin page itself: name from the title, type fingerprints for
    # the devices without a status API, Pi hostname where present.
    _, page = http_get(ip, port, "/", HTTP_TIMEOUT)
    m = re.search(r"<title>(.*?)</title>", page, re.I | re.S)
    title = m.group(1) if m else ""
    if not info["type"]:
        if "metar-micro admin" in title:
            info["type"] = "metar-micro"
            _page_update_flags(page, info)
        elif "Painter Clock" in title:
            info["type"] = "Painter Clock"
            _page_update_flags(page, info)
        elif port == 8080 and "Visual Logbook" in title:
            info["type"] = "Visual Logbook"
            _page_update_flags(page, info)
            pm = re.search(r"(\d+)\s*of\s*\d+\s*planes", page)
            if pm:
                info["lines"].append(pm.group(1) + " planes on the frame")
        elif "LS Lite Micro" in title:
            info["type"] = "LS Lite Micro"
        elif "LiveSectional Lite" in title:
            info["type"] = "LiveSectional Lite"
        elif "LiveSectional" in page:
            info["type"] = "LiveSectional (original)"
        else:
            return "other"
    if info["type"] == "LS Lite Micro":
        info["name"] = name_from_title(title, "LS Lite Micro")
    elif info["type"] == "LiveSectional Lite":
        info["name"] = name_from_title(title, "LiveSectional Lite")
        pm = re.search(r"Pi:\s*([A-Za-z0-9_.\-]+)", page)
        if pm:
            info["hostname"] = pm.group(1)
    if not info["name"]:
        info["name"] = info["hostname"]
    return info


def scan(subnets):
    hosts = []
    for net in subnets:
        try:
            hosts.extend(str(h) for h in ipaddress.ip_network(net).hosts())
        except ValueError:
            pass
    hosts = sorted(set(hosts))
    devices, others = [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for result in pool.map(probe_host, hosts):
            if result == "other":
                others += 1
            elif result:
                devices.append(result)
    macs = arp_table()
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        names = list(pool.map(reverse_name, [d["ip"] for d in devices]))
    for d, rname in zip(devices, names):
        d["mac"] = macs.get(d["ip"], "")
        if not d["name"] and rname:
            d["name"] = rname
        if not d["hostname"] and rname:
            d["hostname"] = rname
    devices.sort(key=lambda d: (TYPE_ORDER.get(d["type"], 99),
                                (d["name"] or "~").lower(), d["ip"]))
    return {"scanned_at": time.strftime("%a %b %d, %I:%M:%S %p"),
            "subnets": subnets, "hosts_scanned": len(hosts),
            "maps": devices, "others": others}


def get_scan(subnets, force=False):
    key = ",".join(subnets)
    with _cache_lock:
        fresh = (time.time() - _cache["when"] < CACHE_SECONDS
                 and _cache["key"] == key)
        if fresh and not force:
            return _cache["result"]
    result = scan(subnets)
    with _cache_lock:
        _cache.update(when=time.time(), key=key, result=result)
    return result


# ---------------------------------------------------------------- updater

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_update_lock = threading.Lock()
_update_cache = {"when": 0.0, "result": None}
_updating = {"active": False}


def _git(args, cwd, timeout=30):
    try:
        r = subprocess.run(["git", "-C", cwd] + args,
                           capture_output=True, text=True,
                           timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), \
            (r.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def git_checkout_info(cwd=None):
    """{"head", "short"} if cwd is a git checkout, else None."""
    cwd = cwd or SCRIPT_DIR
    if not os.path.isdir(os.path.join(cwd, ".git")):
        return None
    rc, head, _ = _git(["rev-parse", "HEAD"], cwd)
    if rc != 0:
        return None
    _, short, _ = _git(["rev-parse", "--short", "HEAD"], cwd)
    return {"head": head, "short": short}


def _remote_ref(cwd):
    rc, ref, _ = _git(["symbolic-ref", "--short",
                       "refs/remotes/origin/HEAD"], cwd)
    return ref if rc == 0 and ref else "origin/main"


def update_check(cwd=None, force=False):
    """Is a newer Project Finder waiting on GitHub?

    Only meaningful in a git checkout (the Pi's clone). A loose copy
    of the file - the Chromebook's, say - reports {"repo": False}.
    Results are cached for UPDATE_CACHE_SECONDS; the check is a
    `git fetch` plus a commit count, nothing more.
    """
    cwd = cwd or SCRIPT_DIR
    info = git_checkout_info(cwd)
    if info is None:
        return {"repo": False}
    with _update_lock:
        if not force and _update_cache["result"] is not None \
                and time.time() - _update_cache["when"] \
                < UPDATE_CACHE_SECONDS:
            return _update_cache["result"]
    result = {"repo": True, "current": info["short"]}
    rc, _, err = _git(["fetch", "--quiet", "origin"], cwd, timeout=30)
    if rc != 0:
        result.update(available=None,
                      error="git fetch failed: " + (err or "?")[:200])
    else:
        ref = _remote_ref(cwd)
        _, behind, _ = _git(["rev-list", "--count", "HEAD.." + ref], cwd)
        _, latest, _ = _git(["rev-parse", "--short", ref], cwd)
        try:
            behind = int(behind)
        except ValueError:
            behind = 0
        result.update(available=behind > 0, behind=behind,
                      latest=latest)
    with _update_lock:
        _update_cache.update(when=time.time(), result=result)
    return result


def do_update(cwd=None, restart=True):
    """Pull the checkout up to GitHub, verify it landed, restart.

    Verification is the Bible Clock lesson: a pull that did not
    actually move HEAD to the fetched ref, or that left tracked
    files modified, is reported as a failure and nothing restarts.
    The restart is a plain exit - the systemd unit (Restart=always)
    relaunches the finder on the new code; run by hand, the finder
    simply stops and can be relaunched.
    """
    cwd = cwd or SCRIPT_DIR
    info = git_checkout_info(cwd)
    if info is None:
        return {"ok": False, "error": "not a git checkout"}
    with _update_lock:
        if _updating["active"]:
            return {"ok": False,
                    "error": "an update is already in progress"}
        _updating["active"] = True
    try:
        rc, _, err = _git(["fetch", "--quiet", "origin"], cwd,
                          timeout=30)
        if rc != 0:
            return {"ok": False,
                    "error": "git fetch failed: " + (err or "?")[:200]}
        ref = _remote_ref(cwd)
        rc, _, err = _git(["pull", "--ff-only"], cwd, timeout=60)
        if rc != 0:
            return {"ok": False,
                    "error": "git pull failed: " + (err or "?")[:200]}
        after = git_checkout_info(cwd)
        _, behind, _ = _git(["rev-list", "--count", "HEAD.." + ref],
                            cwd)
        _, status, _ = _git(["status", "--porcelain",
                             "--untracked-files=no"], cwd)
        try:
            behind = int(behind)
        except ValueError:
            behind = -1
        if after is None or behind != 0 or status:
            return {"ok": False,
                    "error": "pull did not land cleanly - "
                             "not restarting"}
        changed = after["head"] != info["head"]
        if changed and restart:
            threading.Timer(0.75, lambda: os._exit(0)).start()
        return {"ok": True, "changed": changed,
                "from": info["short"], "to": after["short"]}
    finally:
        with _update_lock:
            _updating["active"] = False


# ---------------------------------------------------------------- the page

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>&#128295;</text></svg>">
<title>Project Finder</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto;
         max-width: 880px; padding: 0 1rem; color: #1c2733;
         background: #f6f8fa; }
  h1 { font-size: 1.4rem; margin-bottom: .2rem; }
  .sub { color: #5a6a78; margin-top: 0; }
  .bar { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center;
         margin: 1rem 0; }
  input[type=text] { padding: .45rem .6rem; border: 1px solid #b9c4cd;
         border-radius: 6px; min-width: 260px; font: inherit; }
  button { padding: .45rem 1rem; border: 0; border-radius: 6px;
         background: #1668b4; color: #fff; font: inherit; cursor: pointer; }
  button:disabled { opacity: .5; }
  table { border-collapse: collapse; width: 100%; background: #fff;
          border-radius: 8px; overflow: hidden;
          box-shadow: 0 1px 3px rgba(20,40,60,.12); }
  th, td { text-align: left; padding: .6rem .7rem; vertical-align: top; }
  th { background: #e9eff4; font-size: .82rem; text-transform: uppercase;
       letter-spacing: .04em; color: #44586a; }
  tr + tr td { border-top: 1px solid #e3e9ee; }
  .badge { display: inline-block; padding: .12rem .5rem; border-radius: 99px;
           font-size: .78rem; font-weight: 600; white-space: nowrap; }
  .micro { background: #d9f0e6; color: #0c5c3a; }
  .lite { background: #dbe9f8; color: #144f86; }
  .orig { background: #e6e2d8; color: #5c5136; }
  .ticker { background: #fde8d7; color: #8a4b12; }
  .metar { background: #e9e4f5; color: #4a3485; }
  .painter { background: #fbe3ec; color: #7c2145; }
  .logbook { background: #d7f0f2; color: #0d5a5e; }
  .ledwall { background: #e2e3ff; color: #333a9e; }
  .tvmsg { background: #fff3bf; color: #7a5b00; }
  .runway { background: #fde68a; color: #92400e; }
  .chip { display: inline-block; padding: .1rem .45rem; border-radius: 4px;
          font-size: .78rem; font-weight: 600; }
  .on { background: #e2f4e4; color: #14652a; }
  .off { background: #eceff1; color: #546e7a; }
  .warn { background: #fff3cd; color: #7a5b00; }
  .bad { background: #f8d7da; color: #842029; }
  .dot { display: inline-block; width: .62rem; height: .62rem;
         border-radius: 50%; margin: 0 .15rem 0 .45rem; }
  .dim { color: #6b7b89; font-size: .85rem; }
  a.admin { font-weight: 600; color: #1668b4; text-decoration: none; }
  a.admin:hover { text-decoration: underline; }
  #status { min-height: 1.2em; }
  .spin { display: inline-block; animation: r 1s linear infinite; }
  @keyframes r { to { transform: rotate(360deg); } }
</style></head><body>
<h1>&#128295; Project Finder</h1>
<p class="sub">Every one of your projects answering on your local network.</p>
<div class="bar">
  <label>Subnet <input type="text" id="subnet" value="__SUBNETS__"></label>
  <button id="scan">&#8635; Rescan</button>
  <label class="dim"><input type="checkbox" id="auto" checked>
    auto-refresh every 5 min</label>
</div>
<p id="status" class="dim"></p>
<div id="results"></div>
<p class="dim">Personal tool - scans the project ports (80, 5000 and
8080) on your own subnet only, nothing leaves your network. A device
that is powered off, or on a different network (another house), will
not appear - run the finder on that network to see it.</p>
<div id="updatebox" class="dim" style="margin-top:1.5rem"></div>
<script>
var statusEl = document.getElementById('status');
var resultsEl = document.getElementById('results');
var btn = document.getElementById('scan');
var CATCOLORS = {VFR:'#2e9e4f', MVFR:'#1668b4', IFR:'#d33',
                 LIFR:'#c0c', NODATA:'#9aa7b1'};
var BADGES = {'LS Lite Micro':'micro', 'LiveSectional Lite':'lite',
  'LiveSectional (original)':'orig', 'LED Ticker':'ticker',
  'metar-micro':'metar', 'Painter Clock':'painter',
  'Visual Logbook':'logbook', 'LEDWALL':'ledwall',
  'TV Messenger':'tvmsg', 'Runway Light':'runway'};
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g,
  function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
function typeBadge(t) {
  return '<span class="badge ' + (BADGES[t] || 'orig') + '">' +
    esc(t) + '</span>';
}
function linksHtml(d) {
  if (!d.links || !d.links.length) return '';
  var items = d.links.map(function (l) {
    var note = l.note ? ' <span class="dim">' + esc(l.note) +
      '</span>' : '';
    return '<li><a class="admin" href="' + esc(l.url) +
      '" target="_blank">' + esc(l.name) + '</a>' + note + '</li>';
  }).join('');
  return '<h2 style="font-size:1.05rem;margin:1.2rem 0 .3rem">' +
    'Pinned links</h2><p class="sub" style="margin:.1rem 0 .3rem">' +
    'Pages the scan cannot discover - behind another router, or no ' +
    'status API.</p><ul style="margin:.2rem 0;padding-left:1.2rem">' +
    items + '</ul>';
}
function render(d) {
  statusEl.textContent = 'Scanned ' + d.hosts_scanned + ' addresses on ' +
    d.subnets.join(', ') + ' - found ' + d.maps.length + ' device' +
    (d.maps.length === 1 ? '' : 's') + ' (' + d.others +
    ' other web devices) - ' + d.scanned_at;
  if (!d.maps.length) {
    resultsEl.innerHTML = '<p>No projects answered. Are they powered ' +
      'on and on this network?</p>' + linksHtml(d);
    return;
  }
  var rows = d.maps.map(function (m) {
    var chips = '';
    if (m.map_on === true) chips += '<span class="chip on">ON</span> ';
    if (m.map_on === false) chips += '<span class="chip off">OFF</span> ';
    var flaggedUpdate = false;
    (m.flags || []).forEach(function (f) {
      if (f.text.indexOf('update available') === 0) flaggedUpdate = true;
      chips += '<span class="chip ' + esc(f.cls) + '">' + esc(f.text) +
        '</span> ';
    });
    if (m.update_available && !flaggedUpdate)
      chips += '<span class="chip warn">update available</span> ';
    if (m.offline)
      chips += '<span class="chip bad">Board Not Running</span> ';
    var detail = '';
    if (m.reporting != null) {
      var counts = '';
      Object.keys(m.counts || {}).forEach(function (k) {
        if (CATCOLORS[k])
          counts += '<span class="dot" style="background:' + CATCOLORS[k] +
            '"></span>' + k + ' ' + m.counts[k];
      });
      detail += m.reporting + ' / ' + m.total + ' reporting<br>' + counts;
    }
    if (m.last_fetch)
      detail += (detail ? '<br>' : '') + 'Last fetch: ' +
        esc(m.last_fetch);
    if (m.offline && m.offline_detail)
      detail += '<br><span class="dim">' + esc(m.offline_detail) +
        '</span>';
    (m.lines || []).forEach(function (ln) {
      detail += (detail ? '<br>' : '') + esc(ln);
    });
    if (!detail) detail = '<span class="dim">-</span>';
    var name = '<strong>' + esc(m.name || m.type) + '</strong>';
    var host = (m.hostname && m.hostname !== m.name) ?
      '<br><span class="dim">' + esc(m.hostname) + '</span>' : '';
    var mac = m.mac ? '<br><span class="dim">' + esc(m.mac) + '</span>' : '';
    return '<tr><td>' + name + host + '</td><td>' + typeBadge(m.type) +
      '<br>' + chips + '</td><td><a class="admin" href="' + m.url +
      '" target="_blank">' + m.ip + '</a>' + mac + '</td><td>' +
      detail + '</td></tr>';
  }).join('');
  resultsEl.innerHTML = '<table><tr><th>Device</th><th>Type</th><th>IP ' +
    'address</th><th>Details</th></tr>' + rows + '</table>' +
    linksHtml(d);
}
function runScan(force) {
  btn.disabled = true;
  statusEl.innerHTML = '<span class="spin">&#8635;</span> Scanning...';
  var net = document.getElementById('subnet').value.trim();
  try { localStorage.setItem('pf-subnet', net); } catch (e) {}
  fetch('/api/scan?force=' + (force ? '1' : '0') + '&subnet=' +
        encodeURIComponent(net))
    .then(function (r) { return r.json(); })
    .then(render)
    .catch(function (e) { statusEl.textContent = 'Scan failed: ' + e; })
    .finally(function () { btn.disabled = false; });
}
btn.addEventListener('click', function () { runScan(true); });
var updateEl = document.getElementById('updatebox');
function renderUpdate(d) {
  if (!d || d.repo === false) {
    updateEl.textContent = 'Updates: this copy is not a git ' +
      'checkout, so there is no built-in updater - replace the ' +
      'file by hand.';
    return;
  }
  var txt = 'Project Finder version ' + esc(d.current) + '. ';
  if (d.error) {
    updateEl.innerHTML = txt + 'Update check failed: ' +
      esc(d.error) + ' ' +
      '<button id="updchk" style="padding:.3rem .8rem">Check ' +
      'for updates</button>';
    wireCheck();
    return;
  }
  if (d.available) {
    updateEl.innerHTML = txt +
      '<span class="chip warn">update available</span> ' +
      '<button id="upd" style="padding:.3rem .8rem">Update now' +
      '</button> <span id="updmsg"></span>';
    document.getElementById('upd').addEventListener('click',
      doUpdateNow);
  } else {
    updateEl.innerHTML = txt + 'Up to date. ' +
      '<button id="updchk" style="padding:.3rem .8rem">Check ' +
      'for updates</button>';
    wireCheck();
  }
}
function wireCheck() {
  var b = document.getElementById('updchk');
  if (!b) { return; }
  b.addEventListener('click', function () {
    b.disabled = true;
    b.textContent = 'Checking...';
    fetch('/api/update?force=1')
      .then(function (r) { return r.json(); })
      .then(renderUpdate)
      .catch(function () {
        updateEl.textContent = 'Update check failed - refresh ' +
          'the page to try again.';
      });
  });
}
function doUpdateNow() {
  var btn2 = document.getElementById('upd');
  var msg = document.getElementById('updmsg');
  btn2.disabled = true;
  msg.textContent = 'Updating...';
  fetch('/api/update', {method: 'POST'})
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (!d.ok) {
        msg.textContent = 'Update failed: ' + d.error;
        btn2.disabled = false;
        return;
      }
      if (!d.changed) { msg.textContent = 'Already up to date.'; return; }
      msg.textContent = 'Updated ' + d.from + ' -> ' + d.to +
        ' - restarting...';
      var tries = 0;
      var iv = setInterval(function () {
        tries++;
        fetch('/api/update').then(function (r) {
          if (r.ok) { clearInterval(iv); location.reload(); }
        }).catch(function () {});
        if (tries > 20) {
          clearInterval(iv);
          msg.textContent = 'Updated ' + d.from + ' -> ' + d.to +
            '. If this page does not reload on its own, refresh ' +
            'in a few seconds.';
        }
      }, 1500);
    })
    .catch(function (e) {
      msg.textContent = 'Update failed: ' + e;
      btn2.disabled = false;
    });
}
fetch('/api/update').then(function (r) { return r.json(); })
  .then(renderUpdate).catch(function () {});
setInterval(function () {
  if (document.getElementById('auto').checked) runScan(true);
}, 300000);
try {
  var savedNet = localStorage.getItem('pf-subnet');
  if (savedNet) document.getElementById('subnet').value = savedNet;
} catch (e) {}
runScan(false);
</script>
</body></html>
"""


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, result, code=200):
        body = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.startswith("/api/update"):
            result = do_update()
            self._send_json(result, 200 if result.get("ok") else 400)
        else:
            self.send_error(404)

    def do_GET(self):
        if self.path.startswith("/api/update"):
            query = self.path.split("?", 1)[1] if "?" in self.path \
                else ""
            params = dict(p.split("=", 1) for p in query.split("&")
                          if "=" in p)
            self._send_json(update_check(
                force=params.get("force") == "1"))
        elif self.path.startswith("/api/scan"):
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            params = dict(p.split("=", 1) for p in query.split("&")
                          if "=" in p)
            from urllib.parse import unquote_plus
            raw = unquote_plus(params.get("subnet", "")).strip()
            subnets = [s.strip() for s in raw.split(",") if s.strip()] \
                or default_subnets()
            result = dict(get_scan(subnets,
                                   force=params.get("force") == "1"))
            result["links"] = load_extra_links()
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path in ("/", "/index.html"):
            page = PAGE.replace("__SUBNETS__",
                                html.escape(", ".join(default_subnets())))
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)


def main():
    ap = argparse.ArgumentParser(description="Find your projects on "
                                             "the local network.")
    ap.add_argument("--port", type=int, default=PAGE_PORT,
                    help="port for the finder page (default %d)" % PAGE_PORT)
    ap.add_argument("--host", default="127.0.0.1",
                    help="interface to serve the page on (default "
                         "127.0.0.1 - this machine only; use 0.0.0.0 "
                         "when a Pi hosts the page for the network)")
    ap.add_argument("--no-browser", action="store_true",
                    help="don't open the browser automatically")
    ap.add_argument("--subnet", default="",
                    help="subnet(s) to scan, comma-separated, e.g. "
                         "192.168.87.0/24 - overrides auto-detection "
                         "and project_finder.json")
    args = ap.parse_args()
    if args.subnet:
        global CLI_SUBNETS
        CLI_SUBNETS = [s.strip() for s in args.subnet.split(",")
                       if s.strip()]
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    shown = args.host
    if shown == "0.0.0.0":
        shown = primary_lan_ip() or shown
    url = "http://%s:%d/" % (shown, args.port)
    print("Project Finder running at %s" % url)
    print("Scanning subnet(s): %s" % (", ".join(default_subnets())
                                      or "(none detected - type one in)"))
    print("Leave this window open while you use it; Ctrl+C stops it.")
    if not args.no_browser:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
