import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class NotificationConfigurationError(RuntimeError):
    pass


class TelegramNotificationError(RuntimeError):
    pass


def send_telegram_notification(message: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise NotificationConfigurationError(
            "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to enable Telegram notifications."
        )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urlencode({"chat_id": chat_id, "text": message}).encode()
    request = Request(url, data=payload, method="POST")

    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise TelegramNotificationError("Telegram notification delivery failed.") from error

    if not result.get("ok"):
        raise TelegramNotificationError("Telegram rejected the notification.")
