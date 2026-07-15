"""Bangumi OAuth 授权工具。

帮助用户完成首次 OAuth 授权，支持两种模式：
- 自动模式：启动本地 HTTP 服务器接收回调
- 手动模式：用户手动复制授权码
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import http.server
import urllib.parse
import webbrowser

# 确保直接运行 python src/authorize.py 时也能找到 src 包
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

from src.config import load_config, save_config
from src.bgm_client import CLIENT_ID, CLIENT_SECRET

logger = logging.getLogger(__name__)

REDIRECT_URI = "http://localhost:12345"
AUTH_URL = "https://bgm.tv/oauth/authorize"
TOKEN_URL = "https://bgm.tv/oauth/access_token"
DEFAULT_UA = "mpv-bgm-sync/1.0"
LISTEN_PORT = 12345
REQUEST_TIMEOUT = 15  # seconds


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    """处理 OAuth 回调请求的 HTTP handler。"""

    # Class-level variable set before the server starts.
    code: str | None = None
    error: str | None = None

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path not in ("/", "/callback"):
            self._send_page("Error", "Invalid callback path.")
            return

        params = urllib.parse.parse_qs(parsed.query)
        auth_code = params.get("code", [None])[0]
        err = params.get("error", [None])[0]

        if err:
            _CallbackHandler.error = err
            logger.error("OAuth error from provider: %s", err)
            self._send_page("Authorization failed", f"Error: {err}")
            return

        if not auth_code:
            _CallbackHandler.error = "No code in callback"
            self._send_page("Authorization failed", "No authorization code received.")
            return

        _CallbackHandler.code = auth_code
        logger.info("Received authorization code")
        self._send_page("Authorization successful", "You may close this window now.")

    def _send_page(self, title: str, message: str) -> None:
        body = (
            f"<html><head><title>{title}</title></head>"
            f"<body><h1>{title}</h1><p>{message}</p>"
            "<p>This window will close automatically.</p></body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, fmt: str, *args: object) -> None:
        """Redirect server logs to our logger."""
        logger.debug(fmt, *args)


def _exchange_code(
    client_id: str,
    client_secret: str,
    code: str,
) -> dict:
    """用 authorization code 交换 access_token / refresh_token。"""
    resp = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": REDIRECT_URI,
        },
        headers={"User-Agent": DEFAULT_UA},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def _save_tokens(config: dict, data: dict) -> None:
    """将令牌写入配置文件。"""
    config["bangumi"]["access_token"] = data["access_token"]
    config["bangumi"]["refresh_token"] = data.get("refresh_token", "")
    save_config(config)


def auto_authorize(client_id: str, client_secret: str) -> None:
    """自动模式：启动本地服务器并等待 OAuth 回调。

    流程:
    1. 启动 HTTP 服务器监听 localhost:12345
    2. 打开浏览器跳转到授权页面
    3. 等待用户授权并获取 code
    4. 用 code 换取 token 并保存
    """
    server = http.server.HTTPServer(("127.0.0.1", LISTEN_PORT), _CallbackHandler)

    # Build the authorization URL
    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
        }
    )
    authorize_url = f"{AUTH_URL}?{auth_params}"

    print("Opening browser for Bangumi authorization...")
    print(f"If it does not open automatically, visit:\n  {authorize_url}\n")
    webbrowser.open(authorize_url)

    print("Waiting for authorization callback (timeout 120s)...")
    try:
        server.handle_request()
    except Exception as exc:
        logger.error("Server error during callback: %s", exc)
    finally:
        server.server_close()

    # Check results
    if _CallbackHandler.code:
        print("\nExchanging code for tokens...")
        try:
            token_data = _exchange_code(client_id, client_secret, _CallbackHandler.code)
            config = load_config()
            _save_tokens(config, token_data)
            print("Authorization successful! Tokens saved.")
        except requests.RequestException as exc:
            print(f"Failed to exchange code: {exc}")
        except KeyError as exc:
            print(f"Invalid token response: missing field {exc}")
    else:
        error_msg = _CallbackHandler.error or "No code received"
        print(f"\nAuthorization failed: {error_msg}")


def manual_authorize(client_id: str, client_secret: str) -> None:
    """手动模式：用户复制授权码后粘贴输入。"""
    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
        }
    )
    authorize_url = f"{AUTH_URL}?{auth_params}"

    print("Please visit the following URL to authorize:")
    print(f"  {authorize_url}\n")

    code = input("Paste the authorization code here: ").strip()
    if not code:
        print("Empty code provided. Aborting.")
        return

    print("\nExchanging code for tokens...")
    try:
        token_data = _exchange_code(client_id, client_secret, code)
        config = load_config()
        _save_tokens(config, token_data)
        print("Authorization successful! Tokens saved.")
    except requests.RequestException as exc:
        print(f"Failed to exchange code: {exc}")
    except KeyError as exc:
        print(f"Invalid token response: missing field {exc}")


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="Bangumi OAuth Authorization Tool")
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Use manual mode (paste authorization code)",
    )
    args = parser.parse_args()

    if args.manual:
        manual_authorize(CLIENT_ID, CLIENT_SECRET)
    else:
        auto_authorize(CLIENT_ID, CLIENT_SECRET)


if __name__ == "__main__":
    main()
