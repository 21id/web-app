"""community.21id.uz/<code>: a page that opens the bot, which checks who may join.

It reads no data and never sees the Telegram invite, so a code reveals nothing here.
"""

from html import escape

from fastapi import APIRouter, Path, Request
from fastapi.responses import HTMLResponse

router = APIRouter()
CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
TEXT = {
    "en": (
        "Join a community chat",
        "Continue in the 21ID bot. It checks that this link is for you and then "
        "shows the button to join.",
        "Open in Telegram",
    ),
    "ru": (
        "Вступить в чат сообщества",
        "Продолжите в боте 21ID. Он проверит, что ссылка для вас, и покажет кнопку "
        "вступления.",
        "Открыть в Telegram",
    ),
    "uz": (
        "Hamjamiyat chatiga qoʻshilish",
        "21ID botida davom eting. U havola siz uchun ekanini tekshiradi va qoʻshilish "
        "tugmasini koʻrsatadi.",
        "Telegramda ochish",
    ),
    "uz_new": (
        "Hamjamiyat çatiga qōşiliş",
        "21ID botida davom eting. U havola siz uçun ekanini tekşiradi va qōşiliş "
        "tugmasini kōrsatadi.",
        "Telegramda oçiş",
    ),
    "tg": (
        "Ҳамроҳ шудан ба чати ҷамоат",
        "Дар боти 21ID идома диҳед. Он месанҷад, ки пайванд барои шумост, ва тугмаи "
        "ҳамроҳшавиро нишон медиҳад.",
        "Кушодан дар Telegram",
    ),
}
LANGUAGES = {"en": "en", "ru": "ru", "uz": "uz_new", "tg": "tg"}
PAGE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>21ID · {title}</title>
<style>
:root{{color-scheme:light dark;--bg:#f5f6f5;--card:#fff;--text:#171a19;--action:#0a6fbd}}
@media (prefers-color-scheme:dark){{:root{{--bg:#161616;--card:#202020;--text:#f2f2f2}}}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;
box-sizing:border-box;background:var(--bg);color:var(--text);
font:16px/1.5 Manrope,system-ui,sans-serif}}
main{{max-width:420px;background:var(--card);border-radius:20px;padding:32px 24px}}
h1{{font-size:22px;margin:0 0 12px}}
a{{display:block;text-align:center;background:var(--action);color:#fff;
border-radius:8px;padding:12px;text-decoration:none;font-weight:700;margin-top:24px}}
</style>
</head>
<body><main><h1>{title}</h1><p>{text}</p><a href="{url}">{button}</a></main></body>
</html>
"""


def language(header: str) -> str:
    for part in header.split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code in LANGUAGES:
            return LANGUAGES[code]
    return "en"


@router.get("/api/public/community-link/{code}", include_in_schema=False)
def page(request: Request, code: str = Path(pattern=r"^[A-Za-z0-9_-]{8,32}$")):
    locale = language(request.headers.get("accept-language", ""))
    title, text, button = TEXT[locale]
    bot = request.app.state.settings.bot_username
    return HTMLResponse(
        PAGE.format(
            lang=locale.replace("_new", "-Latn"),
            title=escape(title),
            text=escape(text),
            button=escape(button),
            url=escape(f"https://t.me/{bot}?start=j_{code}"),
        ),
        headers={
            "Content-Security-Policy": CSP,
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
        },
    )
