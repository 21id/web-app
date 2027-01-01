"""The words of the invitation mails and of the page that stops them."""

from typing import Any

LANGUAGES = {"en": "en", "ru": "ru", "uz": "uz", "uz_new": "uz-Latn", "tg": "tg"}

MAIL: dict[str, dict[str, Any]] = {
    "en": {
        "subject": {
            "invited": "{who} invites you: {title}",
            "changed": "Changed: {title}",
            "cancelled": "Cancelled: {title}",
            "reminder": "Reminder: {title}",
        },
        "intro": {
            "invited": "{who}, a student of School 21, invites you through {app}.",
            "changed": "The details have changed. {who} invited you through {app}.",
            "cancelled": "This is cancelled. {who} had invited you through {app}.",
            "reminder": "This starts soon. {who} invited you through {app}.",
        },
        "own": {
            "subject": {"invited": "Booked: {title}"},
            "intro": {
                "invited": "You booked this in {app}.",
                "changed": "The details have changed. You booked this in {app}.",
                "cancelled": "Your booking in {app} is cancelled.",
                "reminder": "This starts soon. You booked it in {app}.",
            },
            "why": "21ID sent this because of your booking in {app}.",
        },
        "when": "When",
        "where": "Where",
        "open": "Open the invitation",
        "personal": "The link is only for you. Do not pass it on.",
        "why": "21ID sent this because a student entered your address in {app}.",
        "stop": "Do not send me these",
    },
    "ru": {
        "subject": {
            "invited": "{who} приглашает вас: {title}",
            "changed": "Изменено: {title}",
            "cancelled": "Отменено: {title}",
            "reminder": "Напоминание: {title}",
        },
        "intro": {
            "invited": "{who}, студент Школы 21, приглашает вас через {app}.",
            "changed": "Данные изменились. {who} пригласил(а) вас через {app}.",
            "cancelled": "Встреча отменена. {who} приглашал(а) вас через {app}.",
            "reminder": "Скоро начало. {who} пригласил(а) вас через {app}.",
        },
        "own": {
            "subject": {"invited": "Забронировано: {title}"},
            "intro": {
                "invited": "Вы забронировали это в {app}.",
                "changed": "Данные изменились. Вы забронировали это в {app}.",
                "cancelled": "Ваша бронь в {app} отменена.",
                "reminder": "Скоро начало. Вы забронировали это в {app}.",
            },
            "why": "21ID отправил это письмо из-за вашей брони в {app}.",
        },
        "when": "Когда",
        "where": "Где",
        "open": "Открыть приглашение",
        "personal": "Ссылка только для вас. Не передавайте её.",
        "why": "21ID отправил это письмо, потому что студент указал ваш адрес в {app}.",
        "stop": "Не присылать такие письма",
    },
    "uz": {
        "subject": {
            "invited": "{who} sizni taklif qiladi: {title}",
            "changed": "O‘zgardi: {title}",
            "cancelled": "Bekor qilindi: {title}",
            "reminder": "Eslatma: {title}",
        },
        "intro": {
            "invited": "21-maktab talabasi {who} sizni {app} orqali taklif qiladi.",
            "changed": "Ma’lumotlar o‘zgardi. {who} sizni {app} orqali taklif qilgan.",
            "cancelled": "Uchrashuv bekor qilindi. {who} sizni {app} orqali taklif qilgan edi.",
            "reminder": "Tez orada boshlanadi. {who} sizni {app} orqali taklif qilgan.",
        },
        "own": {
            "subject": {"invited": "Band qilindi: {title}"},
            "intro": {
                "invited": "Siz buni {app} ilovasida band qildingiz.",
                "changed": "Ma’lumotlar o‘zgardi. Siz buni {app} ilovasida band qilgansiz.",
                "cancelled": "{app} ilovasidagi bandingiz bekor qilindi.",
                "reminder": "Tez orada boshlanadi. Siz buni {app} ilovasida band qilgansiz.",
            },
            "why": "21ID bu xatni {app} ilovasidagi bandingiz sababli yubordi.",
        },
        "when": "Qachon",
        "where": "Qayerda",
        "open": "Taklifni ochish",
        "personal": "Havola faqat siz uchun. Uni boshqalarga bermang.",
        "why": "21ID bu xatni yubordi, chunki talaba {app} ilovasida manzilingizni kiritdi.",
        "stop": "Menga bunday xat yubormang",
    },
    "uz_new": {
        "subject": {
            "invited": "{who} sizni taklif qiladi: {title}",
            "changed": "Özgardi: {title}",
            "cancelled": "Bekor qilindi: {title}",
            "reminder": "Eslatma: {title}",
        },
        "intro": {
            "invited": "21-maktab talabasi {who} sizni {app} orqali taklif qiladi.",
            "changed": "Ma’lumotlar özgardi. {who} sizni {app} orqali taklif qilgan.",
            "cancelled": "Uçraşuv bekor qilindi. {who} sizni {app} orqali taklif qilgan edi.",
            "reminder": "Tez orada boşlanadi. {who} sizni {app} orqali taklif qilgan.",
        },
        "own": {
            "subject": {"invited": "Band qilindi: {title}"},
            "intro": {
                "invited": "Siz buni {app} ilovasida band qildingiz.",
                "changed": "Ma’lumotlar özgardi. Siz buni {app} ilovasida band qilgansiz.",
                "cancelled": "{app} ilovasidagi bandingiz bekor qilindi.",
                "reminder": "Tez orada boşlanadi. Siz buni {app} ilovasida band qilgansiz.",
            },
            "why": "21ID bu xatni {app} ilovasidagi bandingiz sababli yubordi.",
        },
        "when": "Qaçon",
        "where": "Qayerda",
        "open": "Taklifni oçiş",
        "personal": "Havola faqat siz uçun. Uni boşqalarga bermang.",
        "why": "21ID bu xatni yubordi, çunki talaba {app} ilovasida manzilingizni kiritdi.",
        "stop": "Menga bunday xat yubormang",
    },
    "tg": {
        "subject": {
            "invited": "{who} шуморо даъват мекунад: {title}",
            "changed": "Тағйир ёфт: {title}",
            "cancelled": "Бекор шуд: {title}",
            "reminder": "Ёдоварӣ: {title}",
        },
        "intro": {
            "invited": "Донишҷӯи Мактаби 21 {who} шуморо тавассути {app} даъват мекунад.",
            "changed": "Маълумот тағйир ёфт. {who} шуморо тавассути {app} даъват кардааст.",
            "cancelled": "Вохӯрӣ бекор шуд. {who} шуморо тавассути {app} даъват карда буд.",
            "reminder": "Ба зудӣ оғоз мешавад. {who} шуморо тавассути {app} даъват кардааст.",
        },
        "own": {
            "subject": {"invited": "Фармоиш шуд: {title}"},
            "intro": {
                "invited": "Шумо инро дар {app} фармоиш додед.",
                "changed": "Маълумот тағйир ёфт. Шумо инро дар {app} фармоиш додаед.",
                "cancelled": "Фармоиши шумо дар {app} бекор шуд.",
                "reminder": "Ба зудӣ оғоз мешавад. Шумо инро дар {app} фармоиш додаед.",
            },
            "why": "21ID ин номаро барои фармоиши шумо дар {app} фиристод.",
        },
        "when": "Кай",
        "where": "Дар куҷо",
        "open": "Кушодани даъватнома",
        "personal": "Пайванд танҳо барои шумост. Онро ба дигарон надиҳед.",
        "why": "21ID ин номаро фиристод, зеро донишҷӯ суроғаи шуморо дар {app} ворид кард.",
        "stop": "Ба ман чунин нома нафиристед",
    },
}

STOP_TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "ask": (
            "Stop these mails?",
            "21ID will send no more invitations of apps to your address.",
        ),
        "button": "Stop",
        "done": "Done",
        "done_text": "You will get no more of these mails.",
    },
    "ru": {
        "ask": (
            "Больше не присылать?",
            "21ID больше не будет отправлять на ваш адрес приглашения из приложений.",
        ),
        "button": "Не присылать",
        "done": "Готово",
        "done_text": "Такие письма больше не придут.",
    },
    "uz": {
        "ask": (
            "Xatlar to‘xtatilsinmi?",
            "21ID manzilingizga ilovalardan taklif yubormaydi.",
        ),
        "button": "To‘xtatish",
        "done": "Tayyor",
        "done_text": "Bunday xatlar boshqa kelmaydi.",
    },
    "uz_new": {
        "ask": (
            "Xatlar töxtatilsinmi?",
            "21ID manzilingizga ilovalardan taklif yubormaydi.",
        ),
        "button": "Töxtatiş",
        "done": "Tayyor",
        "done_text": "Bunday xatlar boşqa kelmaydi.",
    },
    "tg": {
        "ask": (
            "Номаҳо қатъ шаванд?",
            "21ID дигар ба суроғаи шумо даъватномаҳои барномаҳоро намефиристад.",
        ),
        "button": "Қатъ кардан",
        "done": "Тайёр",
        "done_text": "Чунин номаҳо дигар намеоянд.",
    },
}

STOP_PAGE = """<!doctype html>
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
button{{width:100%;min-height:48px;background:var(--action);color:#fff;border:0;
border-radius:8px;font:inherit;font-weight:700;margin-top:16px;cursor:pointer}}
</style>
</head>
<body><main><h1>{title}</h1><p>{text}</p>{form}</main></body>
</html>
"""
