import type { Catalog } from '../i18n'

// [English, Russian, Uzbek (old alphabet), Tajik]. The new Uzbek alphabet is spelled from the old one below.
const rows: [string, string, string, string][] = [
  ['It opens inside 21ID, with sign-in already done.', 'Оно открывается внутри 21ID, вход уже выполнен.', 'U 21ID ichida ochiladi, kirish allaqachon bajarilgan.', 'Он дар дохили 21ID кушода мешавад, воридшавӣ аллакай иҷро шудааст.'],
  ['Read the docs', 'Документация', 'Hujjatlarni oʻqish', 'Хондани ҳуҷҷатҳо'],
  ['Security and access', 'Безопасность и доступ', 'Xavfsizlik va ruxsatlar', 'Амният ва дастрасӣ'],
  ['Back to 21ID', 'Вернуться в 21ID', '21ID ga qaytish', 'Бозгашт ба 21ID'],
  ['Build your own', 'Сделайте своё', 'Oʻzingiznikini yarating', 'Аз худ созед'],
  ['Sign in from your terminal', 'Войдите из терминала', 'Terminaldan kiring', 'Аз терминал ворид шавед'],
  ['Create a project', 'Создайте проект', 'Loyiha yarating', 'Лоиҳа созед'],
  ['Publish it', 'Опубликуйте', 'Eʼlon qiling', 'Нашр кунед'],
  ['Featured', 'Рекомендуем', 'Tavsiya etiladi', 'Тавсия'],
  ['Home', 'Главная', 'Bosh sahifa', 'Асосӣ'],
  ['Theme', 'Тема', 'Mavzu', 'Мавзӯъ'],
  ['System', 'Как в системе', 'Tizim boʻyicha', 'Мисли система'],
  ['Light', 'Светлая', 'Yorugʻ', 'Равшан'],
  ['Dark', 'Тёмная', 'Qorongʻi', 'Торик'],
  ['Connected', 'Подключённые', 'Ulangan', 'Пайвастшуда'],
  ['Filter apps', 'Фильтр приложений', 'Ilovalarni saralash', 'Филтри барномаҳо'],
  ['Recently used', 'Недавние', 'Yaqinda ishlatilgan', 'Ба наздикӣ истифодашуда'],
  ['All apps', 'Все приложения', 'Barcha ilovalar', 'Ҳамаи барномаҳо'],
  ['Hi, {name}', 'Привет, {name}', 'Salom, {name}', 'Салом, {name}'],
  ['Show my card', 'Показать карту', 'Kartamni koʻrsatish', 'Нишон додани корт'],
  ['Find a student', 'Найти студента', 'Talabani topish', 'Ёфтани донишҷӯ'],
  ['Open apps', 'Открыть приложения', 'Ilovalarni ochish', 'Кушодани барномаҳо'],
  ['Scan sign-in QR', 'Сканировать QR входа', 'Kirish QR kodini skanerlash', 'Скан кардани QR-и воридшавӣ'],
  ['Quick actions', 'Быстрые действия', 'Tezkor amallar', 'Амалҳои зуд'],
  ['Card not issued yet', 'Карта ещё не выпущена', 'Karta hali chiqarilmagan', 'Корт ҳанӯз дода нашудааст'],
  ['Add a photo', 'Добавить фото', 'Rasm qoʻshish', 'Илова кардани акс'],
  ['Your card shows your initials until you do.', 'Пока на карте ваши инициалы.', 'Hozircha kartada ismingiz bosh harflari turadi.', 'Ҳоло дар корт ҳарфҳои аввали номи шумост.'],
  ['Complete your name', 'Укажите имя и фамилию', 'Ism va familiyani toʻldiring', 'Ному насабро пурра кунед'],
  ['It appears on your card.', 'Они печатаются на карте.', 'Ular kartada koʻrinadi.', 'Онҳо дар корт намоён мешаванд.'],
  ['Link Telegram', 'Привязать Telegram', 'Telegramni ulash', 'Пайваст кардани Telegram'],
  ['Sign in and get notices there.', 'Вход и уведомления через него.', 'U orqali kiring va xabarlar oling.', 'Тавассути он ворид шавед ва огоҳӣ гиред.'],
  ['Set up face sign-in', 'Настроить вход по лицу', 'Yuz orqali kirishni sozlash', 'Танзими воридшавӣ бо чеҳра'],
  ['Optional, you can remove it later.', 'По желанию, можно отключить позже.', 'Ixtiyoriy, keyin oʻchirish mumkin.', 'Ихтиёрӣ, баъдтар хомӯш кардан мумкин.'],
  ['Rejected. Fix it and send a new request.', 'Отклонено. Исправьте и отправьте заново.', 'Rad etildi. Tuzatib, qayta yuboring.', 'Рад шуд. Ислоҳ карда, аз нав фиристед.'],
  ['To do', 'Дела', 'Bajarish kerak', 'Корҳо'],
  ['Nothing is waiting for you.', 'Ничего не ждёт вашего внимания.', 'Sizni kutayotgan ish yoʻq.', 'Ягон кор интизори шумо нест.'],
  ['Browse', 'Все', 'Koʻrish', 'Дидан'],
  ['Find a community to join.', 'Найдите сообщество по душе.', 'Qoʻshiladigan hamjamiyatni toping.', 'Ҷамоаеро барои ҳамроҳ шудан ёбед.'],
  ['Community', 'Сообщество', 'Hamjamiyat', 'Ҷамоа'],
  ['Role', 'Роль', 'Rol', 'Нақш'],
]

const newAlphabet = (text: string) => text.replace(/School|[OoGg]ʻ|[Ss]h|[Cc]h/g, match =>
  ({ 'Oʻ': 'Ö', 'oʻ': 'ö', 'Gʻ': 'Ğ', 'gʻ': 'ğ', Sh: 'Ş', sh: 'ş', Ch: 'Ç', ch: 'ç' })[match] ?? match)

const column = (pick: (row: typeof rows[number]) => string) => Object.fromEntries(rows.map(row => [row[0], pick(row)]))

const home: Catalog = {
  ru: column(row => row[1]),
  uz: column(row => row[2]),
  uz_new: column(row => newAlphabet(row[2])),
  tg: column(row => row[3]),
}

export default home
