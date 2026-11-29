import json
from collections import Counter
from urllib.parse import urlparse

with open("/opt/orionxn/data/extracted_urls.json", encoding="utf-8") as f:
    items = json.load(f)

print("Total unique URLs in file:", len(items))

source_counts = Counter(it.get("source") for it in items)
print("By source:", source_counts)

domains = Counter(urlparse(it["url"]).netloc.lower() for it in items)
print("\nTop 25 domains:")
for dom, cnt in domains.most_common(25):
    print(f"  {dom}: {cnt}")

# Check count if excluding discord cdn / tenor / youtube / etc. or only content
content_urls = [it["url"] for it in items if it.get("source") == "content"]
print("\nUnique URLs from content:", len(set(content_urls)))

# Let's see if there are standard web links (non-discord cdn)
web_urls = [
    it["url"] for it in items if not any(d in it["url"] for d in ["cdn.discordapp.com", "media.discordapp.net"])
]
print("Unique non-discord-cdn URLs:", len(web_urls))

# Non-media urls (no discord cdn, no tenor, no giphy)
non_media_urls = [
    it["url"]
    for it in items
    if not any(d in it["url"] for d in ["cdn.discordapp.com", "media.discordapp.net", "tenor.com", "giphy.com"])
]
print("Unique non-media/gif URLs:", len(non_media_urls))
