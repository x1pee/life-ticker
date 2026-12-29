"""Small Bot API transport. Never log the token-bearing URL or API payloads."""

import http.client
import json
import os
import secrets
import urllib.error
import urllib.request
from pathlib import Path


class TelegramError(Exception):
    def __init__(self, code, delay=0, unchanged=False, missing=False):
        super().__init__("Telegram " + str(code))
        self.code = code
        self.delay = delay
        self.unchanged = unchanged
        self.missing = missing


class Api:
    def __init__(self):
        folder = Path(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/life-token"))
        token = (folder / "bot.token").read_text().strip()
        self.base = "https://api.telegram.org/bot" + token + "/"
        self.admin = int((folder / "owner").read_text())

    def __call__(self, method, **payload):
        files = payload.pop("_files", {})
        if isinstance(payload.get("photo"), bytes):
            files["image"] = ("card.png", "image/png", payload["photo"])
            payload["photo"] = "attach://image"
        if files:
            sep = secrets.token_hex(18)
            content = "multipart/form-data; boundary=" + sep
            body = bytearray()
            for name, value in payload.items():
                if not isinstance(value, str):
                    value = json.dumps(value, ensure_ascii=False)
                body.extend(
                    f'--{sep}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                )
            for name, (filename, mime, binary) in files.items():
                body.extend(
                    f'--{sep}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
                )
                body.extend(binary + b"\r\n")
            body.extend(f"--{sep}--\r\n".encode())
            body = bytes(body)
        else:
            body = json.dumps(payload).encode()
            content = "application/json"
        req = urllib.request.Request(
            self.base + method, data=body, headers={"Content-Type": content}
        )
        try:
            try:
                response = urllib.request.urlopen(
                    req, timeout=payload.get("timeout", 0) + 18
                )
            except urllib.error.HTTPError as error:
                response = error
            with response:
                r = json.load(response)
        except (OSError, ValueError, http.client.HTTPException):
            raise TelegramError(0) from None
        if not r.get("ok"):
            raise TelegramError(
                r.get("error_code", 0),
                r.get("parameters", {}).get("retry_after", 0),
                "message is not modified" in r.get("description", "").lower(),
                "message to delete not found" in r.get("description", "").lower(),
            )
        return r["result"]
