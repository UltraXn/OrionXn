import json
import time
import urllib.request

url = "http://127.0.0.1:20128/v1/chat/completions"

for i in range(8):
    payload = {
        "model": "antigravity/gemini-3.8-flash-tiered",
        "messages": [{"role": "user", "content": f"Ping {i}"}],
        "max_tokens": 5,
    }
    req = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer omniroute-internal"},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            body = resp.read().decode("utf-8")
            print(f"Req {i}: 200 OK in {time.time() - t0:.2f}s")
    except Exception as e:
        print(f"Req {i}: FAILED in {time.time() - t0:.2f}s: {e}")
