#!/usr/bin/env python3
"""Desktop tests for project_finder.py.

A fake network stands in for the real devices. Every fixture is
modelled on the actual payload or admin page the project serves
(status JSON shapes copied from the firmware source; page titles
and update wording copied from the admin templates), so a green
run means the classifier recognizes the fleet as it really is -
including the negatives: a random router page must come back
'other', and a silent address must come back None.
"""

import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "project_finder", os.path.join(HERE, "project_finder.py"))
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

# ---------------------------------------------------------------- fixtures

MICRO_STATUS = json.dumps({
    "stations_reporting": 21, "stations_total": 24,
    "counts": {"VFR": 18, "MVFR": 3}, "last_fetch_pretty":
    "Saturday Nov 18th at 9:55 am", "map_on": True,
    "update_available": True, "offline": False, "offline_detail": ""})
MICRO_PAGE = ("<html><head><title>Garage - LS Lite Micro</title>"
              "</head><body>admin</body></html>")

LITE_STATUS = json.dumps({
    "stations_reporting": 30, "stations_total": 32,
    "counts": {"VFR": 30}, "last_fetch_pretty":
    "Saturday Nov 18th at 9:57 am", "map_on": False,
    "update_available": False, "commits_behind": 0})
LITE_PAGE = ("<html><head><title>Flagstaff - LiveSectional Lite - "
             "Admin</title></head><body>Pi: metar-lite</body></html>")

TICKER_STATUS = json.dumps({
    "ip": "192.168.87.56", "ntp": True, "time": "5:42 PM",
    "subjects": {"clock_normal": True, "metar": True},
    "metar_ids": ["KFLG"], "metar_mode": "translated",
    "metar_ok": True, "stocks": ["AAPL"], "stocks_ok": False,
    "joke_ok": True, "quote_ok": True, "zip_code": "86001",
    "alerts_ok": True, "alerts_active": False, "news_feed": "npr",
    "news_ok": True, "wow_wipe": True, "night_mode": True,
    "night_active": True, "update_available": True,
    "update_files": 2, "update_failed": ""})
TICKER_PAGE = ("<html><head><title>LED Ticker Admin</title></head>"
               "<body>admin</body></html>")

LEDWALL_STATUS = json.dumps({
    "device": "ledwall", "title": "LEDWALL", "version": "3b7b6ad",
    "module": "metar_map", "region": "CONUS", "stations": 2388,
    "dots": 896, "last_fetch": 1764296400.0, "update_available": True,
    "update_behind": 2, "admin": "http://192.168.87.51:5000"})
LEDWALL_PAGE = ("<html><head><title>LEDWALL Admin</title></head>"
                "<body>admin</body></html>")

METARMICRO_PAGE = (
    "<html><head><title>metar-micro admin</title></head><body>"
    "<h2>METAR Micro</h2>"
    "<fieldset><legend>Update</legend>"
    "<div>Update available: 2 file(s)</div></fieldset>"
    "</body></html>")

PAINTER_PAGE = (
    "<html><head><title>Painter Clock</title></head><body>"
    "<h1>Painter Clock</h1>"
    "<p>Update: UPDATE AVAILABLE (1 file(s))</p>"
    "</body></html>")

LOGBOOK_PAGE = (
    "<html><head><title>Visual Logbook</title></head><body>"
    "<h1>Visual Logbook</h1>"
    "<p class=msg><b>Update available</b> - see the Update "
    "section</p><p>3 of 6 planes</p>"
    "</body></html>")

ORIGINAL_PAGE = ("<html><head><title>LiveSectional</title></head>"
                 "<body>LiveSectional map admin</body></html>")

ROUTER_PAGE = ("<html><head><title>Router Admin</title></head>"
               "<body>login</body></html>")

# (ip, port) -> {path: (status, body)}
NET = {
    ("192.168.87.46", 80): {"/api/status": (200, MICRO_STATUS),
                            "/": (200, MICRO_PAGE)},
    ("192.168.87.50", 5000): {"/api/status": (200, LITE_STATUS),
                              "/": (200, LITE_PAGE)},
    ("192.168.87.56", 80): {"/api/status": (200, TICKER_STATUS),
                            "/": (200, TICKER_PAGE)},
    # metar-micro answers /api/status with its admin page (no JSON API)
    ("192.168.87.48", 80): {"/api/status": (200, METARMICRO_PAGE),
                            "/": (200, METARMICRO_PAGE)},
    ("192.168.87.60", 80): {"/api/status": (404, ""),
                            "/": (200, PAINTER_PAGE)},
    ("192.168.0.213", 8080): {"/api/status": (404, ""),
                              "/": (200, LOGBOOK_PAGE)},
    ("192.168.87.70", 5000): {"/api/status": (404, ""),
                              "/": (200, ORIGINAL_PAGE)},
    ("192.168.87.51", 5000): {"/api/status": (200, LEDWALL_STATUS),
                              "/": (200, LEDWALL_PAGE)},
    ("192.168.87.99", 80): {"/api/status": (404, ""),
                            "/": (200, ROUTER_PAGE)},
}

OPEN = set(NET.keys())


def fake_port_open(ip, port):
    return (ip, port) in OPEN


def fake_http_get(ip, port, path, timeout):
    return NET.get((ip, port), {}).get(path, (404, ""))


pf.port_open = fake_port_open
pf.http_get = fake_http_get
pf.arp_table = lambda: {}
pf.reverse_name = lambda ip: ""

FAILURES = []


def check(label, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + label +
          ((" | " + str(extra)) if (extra and not cond) else ""))
    if not cond:
        FAILURES.append(label)


def probe(ip):
    return pf.probe_host(ip)


# ---------------------------------------------------------------- probes

d = probe("192.168.87.46")
check("micro type", d and d["type"] == "LS Lite Micro", d)
check("micro name from title", d["name"] == "Garage", d["name"])
check("micro update flag", d["update_available"] is True)
check("micro reporting", d["reporting"] == 21 and d["total"] == 24)
check("micro url", d["url"] == "http://192.168.87.46/")

d = probe("192.168.87.50")
check("lite type", d and d["type"] == "LiveSectional Lite", d)
check("lite name from title", d["name"] == "Flagstaff", d["name"])
check("lite hostname", d["hostname"] == "metar-lite", d["hostname"])
check("lite map off", d["map_on"] is False)

d = probe("192.168.87.56")
check("ticker type", d and d["type"] == "LED Ticker", d)
check("ticker update flag", d["update_available"] is True)
texts = [f["text"] for f in d["flags"]]
check("ticker update count flag",
      "update available (2 files)" in texts, texts)
check("ticker night flag", "night mode" in texts, texts)
check("ticker feeds-down flag",
      "feeds down: stocks" in texts, texts)
check("ticker zip line", "Alerts ZIP 86001" in d["lines"], d["lines"])

d = probe("192.168.87.48")
check("metar-micro type", d and d["type"] == "metar-micro", d)
check("metar-micro update flag", d["update_available"] is True)
texts = [f["text"] for f in d["flags"]]
check("metar-micro update count flag",
      "update available (2 files)" in texts, texts)

d = probe("192.168.87.60")
check("painter type", d and d["type"] == "Painter Clock", d)
check("painter update flag", d["update_available"] is True)
texts = [f["text"] for f in d["flags"]]
check("painter update count flag",
      "update available (1 files)" in texts, texts)

d = probe("192.168.0.213")
check("logbook type (port 8080)", d and d["type"] == "Visual Logbook", d)
check("logbook url has port", d["url"] == "http://192.168.0.213:8080/",
      d["url"])
check("logbook update flag", d["update_available"] is True)
check("logbook planes line",
      "3 planes on the frame" in d["lines"], d["lines"])

d = probe("192.168.87.70")
check("original type", d and d["type"] == "LiveSectional (original)", d)

d = probe("192.168.87.51")
check("ledwall type", d and d["type"] == "LEDWALL", d)
check("ledwall update flag", d["update_available"] is True)
check("ledwall region line", "Region CONUS" in d["lines"], d["lines"])
check("ledwall stations line",
      "2388 stations reporting" in d["lines"], d["lines"])
check("ledwall url", d["url"] == "http://192.168.87.51:5000/", d["url"])

check("router is 'other'", probe("192.168.87.99") == "other",
      probe("192.168.87.99"))
check("silent host is None", probe("192.168.87.100") is None)

# ---------------------------------------------------------------- full scan

result = pf.scan(["192.168.87.0/24", "192.168.0.0/24"])
types = [d["type"] for d in result["maps"]]
check("scan finds 8 devices", len(result["maps"]) == 8, types)
check("scan counts 1 other", result["others"] == 1, result["others"])
check("scan order is type order",
      types == ["LS Lite Micro", "LiveSectional Lite",
                "LiveSectional (original)", "LED Ticker",
                "metar-micro", "Painter Clock", "Visual Logbook",
                "LEDWALL"],
      types)

# ---------------------------------------------------------------- pinned links

import tempfile

_real_file = pf.__file__
with tempfile.TemporaryDirectory() as tmp:
    pf.__file__ = os.path.join(tmp, "project_finder.py")
    links = pf.load_extra_links()
    check("pinned links default to the shop thermostats page",
          len(links) == 1
          and links[0]["url"] == "http://192.168.87.227:8090/"
          and "Thermostat" in links[0]["name"], links)
    with open(os.path.join(tmp, "project_finder.json"), "w") as f:
        json.dump({"subnets": ["192.168.87.0/24"],
                   "extra_links": [
                       {"name": "A", "url": "http://example.local/"},
                       {"name": "no url - skipped"},
                       {"url": "http://no-name.local/"}]}, f)
    links = pf.load_extra_links()
    check("config extra_links replace the defaults, bad entries skipped",
          len(links) == 1 and links[0]["name"] == "A"
          and links[0]["note"] == "", links)
    check("subnets still read from the same config file",
          pf.load_config_subnets() == ["192.168.87.0/24"],
          pf.load_config_subnets())
pf.__file__ = _real_file

# ---------------------------------------------------------------- updater

import subprocess


def _run(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True,
                   text=True)


with tempfile.TemporaryDirectory() as tmp:
    src = os.path.join(tmp, "src")
    os.mkdir(src)
    _run(["git", "init", "-b", "main"], src)
    _run(["git", "config", "user.email", "t@t"], src)
    _run(["git", "config", "user.name", "t"], src)
    with open(os.path.join(src, "project_finder.py"), "w") as f:
        f.write("v1\n")
    _run(["git", "add", "."], src)
    _run(["git", "commit", "-m", "v1"], src)
    clone = os.path.join(tmp, "clone")
    _run(["git", "clone", src, clone], tmp)

    info = pf.git_checkout_info(clone)
    check("updater sees the clone",
          info is not None and len(info["head"]) == 40, info)
    chk = pf.update_check(clone, force=True)
    check("no update before upstream moves",
          chk.get("available") is False, chk)
    with open(os.path.join(src, "project_finder.py"), "w") as f:
        f.write("v2\n")
    _run(["git", "commit", "-am", "v2"], src)
    chk = pf.update_check(clone, force=True)
    check("update flagged after upstream commit",
          chk.get("available") is True and chk.get("behind") == 1,
          chk)
    res = pf.do_update(clone, restart=False)
    body = open(os.path.join(clone, "project_finder.py")).read()
    check("update pulled and verified",
          res.get("ok") and res.get("changed") and body == "v2\n",
          res)
    chk = pf.update_check(clone, force=True)
    check("up to date after update",
          chk.get("available") is False, chk)
    res = pf.do_update(clone, restart=False)
    check("second update is a clean no-op",
          res.get("ok") and res.get("changed") is False, res)
    check("non-repo has no updater",
          pf.git_checkout_info(tmp) is None)
    check("non-repo update refused",
          pf.do_update(tmp, restart=False)["ok"] is False)

print()
if FAILURES:
    print("FAILED:", len(FAILURES), "check(s):", ", ".join(FAILURES))
    sys.exit(1)
print("All checks passed.")
