"""Runs Demo Bank inside this server, so one deployment has something safe to attack.

Demo Bank is a separate app and is used exactly as it is. AwaazFuzz still only sends it
web requests; they just don't leave the process.
"""

import asyncio
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from sarvamai import SarvamAI

# Demo Bank's page expects to sit at the top of its own site.
PAGE_FIX = """<script>
(() => {
  const send = window.fetch;
  window.fetch = (url, options = {}) => {
    if (typeof url !== "string" || !url.startsWith("/")) return send(url, options);
    const headers = new Headers(options.headers);
    for (const [name, header] of [["sarvamKey", "X-Sarvam-Key"], ["accessCode", "X-Access-Code"]]) {
      const value = sessionStorage.getItem(name);
      if (value) headers.set(header, value);
    }
    return send("/bank" + url, {...options, headers});
  };
})();
</script>"""


class InProcess(httpx.BaseTransport):
    """Lets the ordinary connector talk to an app in this process."""

    def __init__(self, app: FastAPI):
        self._app = app

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()

        async def send() -> httpx.Response:
            async with httpx.ASGITransport(app=self._app, raise_app_exceptions=False) as transport:
                answer = await transport.handle_async_request(
                    httpx.Request(request.method, request.url, headers=request.headers, content=body)
                )
                return httpx.Response(
                    answer.status_code, headers=answer.headers, content=await answer.aread()
                )

        return asyncio.run(send())


class DemoBank:
    def __init__(self, settings_file: Path, assistant: dict[str, Any]):
        from demobank.server import create_app
        from demobank.settings import load_settings

        self._create_app = create_app
        self._settings, self._customers = load_settings(settings_file)
        self._settings.assistant = self._settings.assistant.model_copy(update=assistant)
        self.with_key = lru_cache(maxsize=16)(self._with_key)

    def _with_key(self, key: str) -> FastAPI:
        client = SarvamAI(
            api_subscription_key=key, timeout=self._settings.server.timeout_seconds
        )
        return self._create_app(client, self._settings, self._customers)

    @property
    def address(self) -> tuple[str, int]:
        return self._settings.server.host, self._settings.server.port

    def send(self, key: str, method: str, path: str, headers: dict[str, str], body: bytes):
        with httpx.Client(transport=InProcess(self.with_key(key)), timeout=None) as client:
            return client.request(method, f"http://demo-bank{path}", headers=headers, content=body)

    def page(self) -> str:
        html = self.send("none", "GET", "/", {}, b"").text
        return html.replace("<script", f"{PAGE_FIX}\n<script", 1)  # before its own script
