import json
import re

with open("/opt/orionxn/data/ultraprogramacion_messages.json", encoding="utf-8") as f:
    messages = json.load(f)

print(f"Loaded {len(messages)} messages")

url_pattern = re.compile(r"https?://[^\s<>\"\'\)\]\}]+")

extracted = []
for msg in messages:
    msg_id = msg.get("id")
    author = msg.get("author", {}).get("username", "")
    timestamp = msg.get("timestamp", "")
    content = msg.get("content", "")

    # find urls in content
    urls_in_content = url_pattern.findall(content)
    for u in urls_in_content:
        u_clean = u.rstrip(".,;:!?)>\"'")
        if u_clean:
            extracted.append(
                {"url": u_clean, "source": "content", "author": author, "timestamp": timestamp, "content": content}
            )

    for embed in msg.get("embeds", []):
        eu = embed.get("url")
        if eu:
            eu_clean = eu.rstrip(".,;:!?)>\"'")
            extracted.append(
                {
                    "url": eu_clean,
                    "source": "embed",
                    "title": embed.get("title", ""),
                    "desc": embed.get("description", ""),
                    "author": author,
                    "timestamp": timestamp,
                    "content": content,
                }
            )

    for att in msg.get("attachments", []):
        au = att.get("url")
        if au:
            extracted.append(
                {
                    "url": au,
                    "source": "attachment",
                    "filename": att.get("filename", ""),
                    "author": author,
                    "timestamp": timestamp,
                    "content": content,
                }
            )

print(f"Total entries extracted: {len(extracted)}")

# Deduplicate URLs preserving first seen or rich info
unique_map = {}
for item in extracted:
    url = item["url"]
    if url not in unique_map:
        unique_map[url] = item
    else:
        # if existing has no content or context, enrich it
        if not unique_map[url].get("content") and item.get("content"):
            unique_map[url]["content"] = item.get("content")
        if not unique_map[url].get("title") and item.get("title"):
            unique_map[url]["title"] = item.get("title")

print(f"Total unique URLs: {len(unique_map)}")

with open("/opt/orionxn/data/extracted_urls.json", "w", encoding="utf-8") as f:
    json.dump(list(unique_map.values()), f, ensure_ascii=False, indent=2)

print("Saved to /opt/orionxn/data/extracted_urls.json")
