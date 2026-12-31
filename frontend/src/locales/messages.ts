import type { Catalog } from '../i18n'

// [English, Russian, Uzbek (old alphabet), Tajik]. The new Uzbek alphabet is spelled from the old one below.
const rows: [string, string, string, string][] = [
  ['Kind of message', 'Тип сообщения', 'Xabar turi', 'Навъи паём'],
  ['Optional', 'Обычное', 'Oddiy', 'Оддӣ'],
  ['News and invitations: sent in Telegram to those who linked it, and shown in the portal.', 'Новости и приглашения: приходят в Telegram тем, кто его привязал, и видны на портале.', 'Yangiliklar va takliflar: Telegramni ulaganlarga yuboriladi va portalda koʻrinadi.', 'Хабарҳо ва даъватҳо: ба онҳое, ки Telegram-ро пайваст кардаанд, фиристода мешаванд ва дар портал намоёнанд.'],
  ['Essential', 'Важное', 'Muhim', 'Муҳим'],
  ['Something everyone must know: whoever Telegram does not reach gets an email, even if they turned app messages off.', 'То, что должен знать каждый: кому не дойдёт в Telegram, придёт письмо, даже если сообщения приложений отключены.', 'Hamma bilishi shart boʻlgan narsa: Telegram orqali yetib bormaganlarga, ilova xabarlarini oʻchirgan boʻlsa ham, xat yuboriladi.', 'Он чизе, ки ҳама бояд донанд: ба касе, ки Telegram намерасад, ҳатто агар паёмҳои барномаҳоро хомӯш карда бошад, мактуб меравад.'],
  ['A message for new students cannot be essential.', 'Сообщение для новых студентов не может быть важным.', 'Yangi talabalar uchun xabar muhim boʻla olmaydi.', 'Паём барои донишҷӯёни нав муҳим буда наметавонад.'],
  ['By Telegram', 'В Telegram', 'Telegram orqali', 'Тавассути Telegram'],
  ['By email', 'По почте', 'Email orqali', 'Тавассути почта'],
  ['Only in the portal', 'Только на портале', 'Faqat portalda', 'Танҳо дар портал'],
  ['Emailed', 'Отправлено на почту', 'Emailga yuborilgan', 'Ба почта фиристода шуд'],
  ['Why must everyone get this? At least 10 characters.', 'Почему это должны получить все? Не меньше 10 символов.', 'Nega buni hamma olishi kerak? Kamida 10 ta belgi.', 'Чаро инро ҳама бояд гиранд? Камаш 10 аломат.'],
]

const newAlphabet = (text: string) => text.replace(/School|[OoGg]ʻ|[Ss]h|[Cc]h/g, match =>
  ({ 'Oʻ': 'Ö', 'oʻ': 'ö', 'Gʻ': 'Ğ', 'gʻ': 'ğ', Sh: 'Ş', sh: 'ş', Ch: 'Ç', ch: 'ç' })[match] ?? match)

const column = (pick: (row: typeof rows[number]) => string) => Object.fromEntries(rows.map(row => [row[0], pick(row)]))

const messages: Catalog = {
  ru: column(row => row[1]),
  uz: column(row => row[2]),
  uz_new: column(row => newAlphabet(row[2])),
  tg: column(row => row[3]),
}

export default messages
