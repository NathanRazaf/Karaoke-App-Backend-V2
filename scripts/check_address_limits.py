"""
Checks on a live server whether faking the address header gets around the rate limits.

    python scripts/check_address_limits.py https://YOUR-APP.onrender.com

It only reads: it looks up session code 000000, which the server never hands out, until the
wrong-code limit blocks this network. Then it tries to escape the block with faked headers.
Afterwards nobody on this network can join a session by code for up to 10 minutes, so don't
run it during a party.
"""
import json
import sys
import time
import urllib.error
import urllib.request

HEADERS = ["True-Client-IP", "True_Client_IP", "X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Client-IP",
           "CF-Connecting-IP"]


def wake_up(health_url):
    """A free Render server sleeps when idle and needs about a minute to start"""
    for attempt in range(40):
        try:
            with urllib.request.urlopen(health_url, timeout=60) as response:
                if json.loads(response.read()) == {"status": "ok"}:
                    return
        except (OSError, ValueError):
            pass
        if attempt == 0:
            print("   No answer yet. If it is asleep, waking it can take a minute...")
        time.sleep(3)
    sys.exit(f"The server doesn't answer at {health_url}. Is this the backend's address?")


def look_up(url, headers=None):
    """Return 404 (wrong code, not blocked), 429 (blocked) or 403 (Render's edge refused the
    faked header before it reached the app); stop on anything else"""
    request = urllib.request.Request(url, headers={"User-Agent": "limit-check", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    except OSError as error:
        sys.exit(f"Can't reach the server: {error}")
    if headers and status == 403:
        return status
    try:
        message = json.loads(body).get("error", "")
    except (ValueError, AttributeError):
        message = ""
    if (status, message[:17]) == (404, "Session not found") or (status == 429 and "wrong codes" in message):
        return status
    sys.exit(f"Unexpected answer, is this the backend's address? {status}: {body[:200]!r}")


def main():
    if len(sys.argv) != 2 or not sys.argv[1].startswith(("http://", "https://")):
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/").removesuffix("/api")
    url = base + "/api/sessions/by-code/000000"

    print("0. Checking that the server is awake...")
    wake_up(base + "/health")

    print("1. Entering wrong codes until this network is blocked...")
    tries = next((n for n in range(1, 101) if look_up(url) == 429), None)
    if not tries:
        sys.exit("FAIL: 100 wrong codes and still not blocked. The server probably sees a different "
                 "address each time, so the per-address limits don't work.")
    print(f"   Blocked at try {tries} (expected 41, or fewer if you ran this recently).")

    print("2. Trying to get past the block with faked addresses...")
    bypasses = []
    cases = [[name] for name in HEADERS] + [HEADERS]
    for number, names in enumerate(cases, start=1):
        fake = f"203.0.113.{number}"  # reserved for documentation, never a real visitor
        headers = {name: f"for={fake}" if name == "Forwarded" else fake for name in names}
        label = names[0] if len(names) == 1 else "all together"
        status = look_up(url, headers)
        print(f"   {label:<17} " + {404: "GOT THROUGH", 429: "still blocked", 403: "refused by Render"}[status])
        if status == 404:
            bypasses.append(label)

    if bypasses:
        sys.exit(f"FAIL: faking {', '.join(bypasses)} gets around the limits.")
    if look_up(url) != 429:
        sys.exit("UNCLEAR: the block ran out during the test. Run it again.")
    print("PASS: faked addresses don't get around the limits.\n")
    print("3. One check is left, within the next 10 minutes: on a phone with Wi-Fi OFF, open\n"
          f"   {url}\n"
          '   "Session not found"    = good, each network has its own limit.\n'
          '   "Too many wrong codes" = bad, all visitors share one limit.')


if __name__ == "__main__":
    main()
