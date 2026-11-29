import asyncio
import sys

from navigator.cdp_client import CDPClient


async def main():
    print("[*] Iniciando CDPClient en puerto 9222...")
    client = CDPClient(port=9222, headless=True)
    try:
        await client.start()
        print(f"[+] CDP CONECTADO! Target ID: {client.target_id}")
        print("[*] Navegando a https://example.com...")
        await client.navigate("https://example.com", timeout=10.0)
        res = await client.evaluate("document.title")
        print(f"[+] Titulo de la pagina: '{res}'")
        await client.close()
        print("[+] Test finalizado con exito.")
    except Exception as e:
        print(f"[-] Error en live CDP: {e}", file=sys.stderr)
        if client:
            await client.close()
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
