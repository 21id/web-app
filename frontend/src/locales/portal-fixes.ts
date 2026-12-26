import type { Catalog } from '../i18n'

// [English, Russian, Uzbek (old alphabet), Tajik]. The new Uzbek alphabet is spelled from the old one below.
const rows: [string, string, string, string][] = [
  ['More filters', 'Ещё фильтры', 'Qoʻshimcha filtrlar', 'Филтрҳои бештар'],
  ['Verified', 'Подтверждён', 'Tasdiqlangan', 'Тасдиқшуда'],
  ['Not verified', 'Не подтверждён', 'Tasdiqlanmagan', 'Тасдиқнашуда'],
  ['Blocked the bot', 'Заблокировали бота', 'Botni bloklagan', 'Ботро бастаанд'],
  ['Telegram linked', 'Telegram привязан', 'Telegram ulangan', 'Telegram пайваст аст'],
  ['Has a passkey', 'Есть ключ доступа', 'Passkey bor', 'Passkey дорад'],
  ['Has Face ID', 'Есть Face ID', 'Face ID bor', 'Face ID дорад'],
  ['Has a student card', 'Есть студенческий билет', 'Talaba kartasi bor', 'Корти донишҷӯӣ дорад'],
  ['Owns an app', 'Владеет приложением', 'Ilova egasi', 'Соҳиби барнома'],
  ['In a community', 'Состоит в сообществе', 'Jamoa aʼzosi', 'Узви ҷамоа'],
  ['Registered from', 'Зарегистрирован с', 'Roʻyxatdan oʻtgan sanadan', 'Сабти ном аз'],
  ['Registered to', 'Зарегистрирован по', 'Roʻyxatdan oʻtgan sanagacha', 'Сабти ном то'],
  ['Created from', 'Создано с', 'Yaratilgan sanadan', 'Сохта шуда аз'],
  ['Created to', 'Создано по', 'Yaratilgan sanagacha', 'Сохта шуда то'],
  ['Application name', 'Название приложения', 'Ilova nomi', 'Номи барнома'],
  ['Owner nickname', 'Ник владельца', 'Egasining niki', 'Ники соҳиб'],
  ['Security review', 'Проверка безопасности', 'Xavfsizlik tekshiruvi', 'Санҷиши амният'],
  ['Only core-programme waves are numbered; intensive students get 000.', 'Номера есть только у волн основной программы; участники интенсива получают 000.', 'Faqat asosiy dastur toʻlqinlari raqamlanadi; intensiv talabalari 000 oladi.', 'Танҳо мавҷҳои барномаи асосӣ рақам доранд; донишҷӯёни интенсив 000 мегиранд.'],
  ['Only core-programme waves get a number.', 'Номер получают только волны основной программы.', 'Faqat asosiy dastur toʻlqinlari raqam oladi.', 'Танҳо мавҷҳои барномаи асосӣ рақам мегиранд.'],
  ['Browse apps', 'Все приложения', 'Barcha ilovalar', 'Ҳамаи барномаҳо'],
  ['Your account', 'Ваш аккаунт', 'Hisobingiz', 'Ҳисоби шумо'],
  ['Photo, name and contacts', 'Фото, имя и контакты', 'Surat, ism va kontaktlar', 'Акс, ном ва тамосҳо'],
  ['Devices, passkeys and sign-ins', 'Устройства, ключи доступа и входы', 'Qurilmalar, passkey va kirishlar', 'Дастгоҳҳо, passkey ва воридшавиҳо'],
  ['What others can see', 'Что видят другие', 'Boshqalar nimani koʻradi', 'Дигарон чиро мебинанд'],
  ['Create and manage your apps', 'Создавайте приложения и управляйте ими', 'Ilovalar yarating va boshqaring', 'Барномаҳо созед ва идора кунед'],
  ['Scan', 'Сканировать', 'Skanerlash', 'Скан кардан'],
  ['Scan QR code', 'Сканировать QR-код', 'QR-kodni skanerlash', 'Скан кардани рамзи QR'],
  ['Point at the sign-in code on the other screen', 'Наведите на код входа на другом экране', 'Boshqa ekrandagi kirish kodiga toʻgʻrilang', 'Ба рамзи вуруд дар экрани дигар равона кунед'],
]

const newAlphabet = (text: string) => text.replace(/School|[OoGg][ʻ‘]|[Ss]h|[Cc]h/g, match =>
  ({ 'Oʻ': 'Ö', 'oʻ': 'ö', 'Gʻ': 'Ğ', 'gʻ': 'ğ', 'O‘': 'Ö', 'o‘': 'ö', 'G‘': 'Ğ', 'g‘': 'ğ', Sh: 'Ş', sh: 'ş', Ch: 'Ç', ch: 'ç' })[match] ?? match)

const column = (pick: (row: typeof rows[number]) => string) => Object.fromEntries(rows.map(row => [row[0], pick(row)]))

const fixes: Catalog = {
  ru: column(row => row[1]),
  uz: column(row => row[2]),
  uz_new: column(row => newAlphabet(row[2])),
  tg: column(row => row[3]),
}

export default fixes
