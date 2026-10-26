"""Send synthetic readings exactly as the T-SIM7672G-S3 firmware does.

Example (demo server; register the device first in Monitoring to get its token):

    python scripts/simulate_device.py --url http://127.0.0.1:8010 \\
        --device tsim7672-01 --token <token> --count 12 --interval 300 --fast

``--fast`` sends without waiting while advancing the simulated uptime, which is
useful against a server started with QMS_TELEMETRY_MIN_INTERVAL_S=0.
"""

import argparse
import json
import random
import secrets
import time
import urllib.error
import urllib.request


def reading(seq, interval, boot_id, start_mv, drain_mv):
    volts = start_mv - drain_mv * (seq - 1)
    return {
        "device": None,
        "boot_id": boot_id,
        "seq": seq,
        "uptime_s": 25 + (seq - 1) * interval,
        "bat_mv": round(volts + random.uniform(-6, 6)),
        "modem_mv": round(volts + 4),
        "csq": random.randint(20, 26),
    }


def send(url, token, body):
    request = urllib.request.Request(
        url.rstrip("/") + "/api/telemetry/ingest",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8010")
    parser.add_argument("--device", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--start-mv", type=int, default=4170)
    parser.add_argument("--drain-mv", type=float, default=3.0)
    parser.add_argument("--fast", action="store_true")
    args = parser.parse_args()
    boot_id = secrets.token_hex(4)
    for seq in range(1, args.count + 1):
        body = reading(seq, args.interval, boot_id, args.start_mv, args.drain_mv)
        body["device"] = args.device
        status, text = send(args.url, args.token, body)
        print(f"seq {seq}: HTTP {status} {text}")
        if status >= 400:
            raise SystemExit(1)
        if not args.fast and seq < args.count:
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
