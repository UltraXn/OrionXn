import base64
import json
import time
import urllib.request

# 1x1 red PNG
png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
b64 = base64.b64encode(png_bytes).decode("utf-8")
payload = {
    "model": "antigravity/gemini-3.8-flash-tiered",
    "messages": [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Que ves en esta imagen? Responde en 5 palabras."},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        }
    ],
    "max_tokens": 50,
}
req = urllib.request.Request(
    "http://127.0.0.1:20128/v1/chat/completions",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json", "Authorization": "Bearer omniroute-internal"},
)
t0 = time.time()
try:
    with urllib.request.urlopen(req, timeout=40) as resp:  # noqa: S310
        print(f"SUCCESS {resp.status} in {time.time() - t0:.2f}s:\n", resp.read().decode("utf-8")[:400])
except Exception as e:
    print(f"FAILED in {time.time() - t0:.2f}s:\n", e)
