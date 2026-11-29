import asyncio

from navigator.cdp_client import CDPClient


async def main():
    c = CDPClient(9222, headless=False)
    try:
        await c.start()
        # Eliminar navigator.webdriver via CDP script on new document
        await c.call(
            "Page.addScriptToEvaluateOnNewDocument",
            source="""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.navigator.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en', 'es'] });
        """,
        )
        print("[*] Navegando a eBay Shop URL...")
        await c.navigate("https://www.ebay.com/shop/astro-a-50-gen-5?_nkw=astro+a+50+gen+5")
        title = await c.evaluate("document.title")
        url = await c.evaluate("window.location.href")
        body_text = await c.evaluate("document.body ? document.body.innerText : 'NO BODY'")
        print(f"Title: {title}")
        print(f"URL: {url}")
        print(f"Body snippet:\n{body_text[:1200]}")
    finally:
        await c.close()


if __name__ == "__main__":
    asyncio.run(main())
