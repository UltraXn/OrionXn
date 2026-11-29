import json
import time
import urllib.request

from dotenv import dotenv_values

env = dotenv_values("/opt/orionxn/.env")
token = env.get("DISCORD_TOKEN")

headers = {"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (https://github.com, v1.0)"}

channel_id = "1285430191576842241"
all_messages = []
before = None

print("Starting fetch...")
while True:
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages?limit=100"
    if before:
        url += f"&before={before}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read())
            if not data:
                break
            all_messages.extend(data)
            before = data[-1]["id"]
            print(f"Fetched {len(all_messages)} messages so far...")
            if len(data) < 100:
                break
            time.sleep(0.2)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            retry_after = 2.0
            try:
                err_data = json.loads(e.read())
                retry_after = float(err_data.get("retry_after", 2.0))
            except Exception:
                pass
            print(f"Rate limited, sleeping {retry_after}s...")
            time.sleep(retry_after)
            continue
        else:
            print("HTTP Error:", e)
            break
    except Exception as e:
        print("Error:", e)
        break

print(f"Total messages fetched: {len(all_messages)}")
with open("/opt/orionxn/data/ultraprogramacion_messages.json", "w", encoding="utf-8") as f:
    json.dump(all_messages, f, ensure_ascii=False, indent=2)
print("Saved to /opt/orionxn/data/ultraprogramacion_messages.json")
