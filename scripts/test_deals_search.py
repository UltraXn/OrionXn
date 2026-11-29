import asyncio

from navigator.cdp_client import CDPClient


async def main():
    c = CDPClient(9222, True)
    try:
        await c.start()
        print("[*] Navegando a DuckDuckGo Shopping/Prices...")
        await c.navigate("https://html.duckduckgo.com/html/?q=astro+a50+gen+5+price+ebay+usd")
        text = await c.evaluate("document.body ? document.body.innerText : ''")
        print("\nResultados encontrados:\n")
        lines = [
            line.strip()
            for line in text.split("\n")
            if any(k in line.lower() for k in ["astro", "a50", "$", "usd", "gen 5", "ebay"])
        ]
        for line in lines[:25]:
            print("•", line)
    finally:
        await c.close()


if __name__ == "__main__":
    asyncio.run(main())
