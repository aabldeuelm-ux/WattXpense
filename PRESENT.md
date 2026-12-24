# WattXpense — presentation mode

## Run it (one command)

```bash
cd wattxpense
python3 present.py
```

On macOS you can also double-click `start-mac.command`.

First run creates `.venv`, installs Python deps, and builds the dashboard
(needs Python 3.11+ and Node 20+). Later runs start in seconds. The script:

- starts the backend on port **8011**, bound to the LAN so the ESP32 can reach it
- uses a real SQLite file (`data/wattxpense.db`) — **this fixes the boot bug**
  where the default in-memory database made login/seed fail with 500s
- seeds the demo account only if it has no data yet
  (`demo@wattxpense.local` / `wattxpense-demo`; data is **simulated and labelled**)
- opens the dashboard in your browser
- prints your laptop's LAN IP and the exact `API_BASE` for the firmware, and
  writes a ready-to-paste config block to
  `firmware/esp32_wattxpense/config.generated.txt`
- **watches for hardware**: announces an ESP32 plugged in via USB
  (`/dev/cu.usbserial*`, `SLAB_USBtoUART`, `wchusbserial`, `usbmodem`, …)
  and announces a device coming online via telemetry (`last_seen`)

Press Ctrl+C to stop. Verify without presenting: `python3 present.py --check`.

## Plug in the ESP32

1. Run `python3 present.py` — note the printed LAN IP / `API_BASE`.
2. Plug the ESP32 in via USB. The terminal announces the serial port.
3. If the firmware was flashed with a different `API_BASE`, paste the block
   from `config.generated.txt` into the sketch, fill in Wi-Fi SSID/password
   and the `wxdev_` token (register the device in the dashboard to get one —
   it is shown once), and reflash. Laptop and ESP32 must share one Wi-Fi.
4. When telemetry arrives, the terminal announces the device online and the
   dashboard shows real (non-simulated) readings.

The relay stays **off** unless you deliberately wire and enable it
(`RELAY_HARDWARE_PRESENT`). Nothing here fakes hardware presence.

## USB plug-and-play (no Wi-Fi)
Flash firmware once (set RELAY_HARDWARE_PRESENT=true if relay wired; Wi-Fi
fields can stay placeholder). Register device esp32-main-01 in dashboard,
tick relay, copy wxdev_ token. Then one command:
  python3 present.py --serial --token wxdev_...
Plug ESP32 in via USB: bridge auto-detects port, readings every 5s,
relay toggle in dashboard switches via serial with ack.
Deployed site instead: python3 serial_bridge.py --api https://wattxpense.vercel.app --token wxdev_...
