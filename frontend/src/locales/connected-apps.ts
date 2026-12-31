import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: readonly LocaleRow[] = [
  ['Connected since {date}', 'Подключено с {date}', '{date} dan beri ulangan', 'Аз {date} пайваст аст'],
  ['What it can see', 'Что оно видит', 'Nimalarni koʻradi', 'Чиро мебинад'],
  ['What it can do through other apps', 'Что оно делает через другие приложения', 'Boshqa ilovalar orqali nima qila oladi', 'Тавассути барномаҳои дигар чӣ карда метавонад'],
  ['What it can send', 'Что оно может отправлять', 'Nimalarni yubora oladi', 'Чӣ фиристода метавонад'],
  ['Messages to you in Telegram. An administrator approved their text.', 'Сообщения вам в Telegram. Их текст одобрил администратор.', 'Sizga Telegramda xabarlar. Ularning matnini administrator tasdiqlagan.', 'Паёмҳо ба шумо дар Telegram. Матни онҳоро администратор тасдиқ кардааст.'],
  ['Messages from other students to you. An administrator reads each one first.', 'Сообщения вам от других студентов. Каждое сначала читает администратор.', 'Boshqa talabalardan sizga xabarlar. Har birini avval administrator oʻqiydi.', 'Паёмҳо ба шумо аз донишҷӯёни дигар. Ҳар якеро аввал администратор мехонад.'],
  ['Messages to other students in your name.', 'Сообщения другим студентам от вашего имени.', 'Sizning nomingizdan boshqa talabalarga xabarlar.', 'Паёмҳо ба донишҷӯёни дигар аз номи шумо.'],
  ['Nothing. It cannot send messages.', 'Ничего. Оно не может отправлять сообщения.', 'Hech narsa. U xabar yubora olmaydi.', 'Ҳеҷ чиз. Он паём фиристода наметавонад.'],
  ['It keeps this access when you are not using it, until you turn it off.', 'Доступ остаётся, даже когда вы не пользуетесь приложением, пока вы его не отключите.', 'Siz oʻchirmaguningizcha, foydalanmayotganingizda ham ruxsat saqlanadi.', 'То вақте ки хомӯш накунед, дастрасӣ ҳатто ҳангоми истифода набурдан боқӣ мемонад.'],
  ['Turn off', 'Отключить', 'Oʻchirish', 'Хомӯш кардан'],
  ['Turn off {name}?', 'Отключить {name}?', '{name} oʻchirilsinmi?', '{name} хомӯш карда шавад?'],
  ['It is signed out and loses access to your data. To use it again, you allow it again.', 'Приложение выйдет из аккаунта и потеряет доступ к вашим данным. Чтобы пользоваться снова, разрешите доступ заново.', 'Ilova akkauntdan chiqadi va maʼlumotlaringizga ruxsatini yoʻqotadi. Yana foydalanish uchun qaytadan ruxsat berasiz.', 'Барнома аз аккаунт мебарояд ва дастрасӣ ба маълумоти шуморо гум мекунад. Барои истифодаи дубора аз нав иҷозат медиҳед.'],
  ['Report', 'Пожаловаться', 'Shikoyat qilish', 'Шикоят кардан'],
  ['Reported', 'Жалоба отправлена', 'Shikoyat yuborilgan', 'Шикоят фиристода шуд'],
  ['Tell administrators what is wrong. The developer does not see who reported.', 'Напишите администраторам, что не так. Разработчик не увидит, кто пожаловался.', 'Nima notoʻgʻriligini administratorlarga yozing. Kim shikoyat qilganini ishlab chiquvchi koʻrmaydi.', 'Ба администраторон нависед, ки чӣ нодуруст аст. Таҳиягар намебинад, ки кӣ шикоят кардааст.'],
  ['Report sent. Administrators will look at it.', 'Жалоба отправлена. Администраторы её посмотрят.', 'Shikoyat yuborildi. Administratorlar uni koʻrib chiqadi.', 'Шикоят фиристода шуд. Администраторон онро дида мебароянд.'],
  ['Next: send it for review when it is ready.', 'Дальше: отправьте на проверку, когда будет готово.', 'Keyingi qadam: tayyor boʻlgach, tekshiruvga yuboring.', 'Қадами оянда: вақте ки омода шуд, ба санҷиш фиристед.'],
  ['Next: wait. An administrator will read it and decide.', 'Дальше: подождите. Администратор прочитает и решит.', 'Keyingi qadam: kuting. Administrator oʻqib, qaror qiladi.', 'Қадами оянда: интизор шавед. Администратор мехонад ва қарор медиҳад.'],
  ['Nothing to do: it works for everyone.', 'Делать ничего не нужно: работает для всех.', 'Hech narsa qilish shart emas: hamma uchun ishlaydi.', 'Коре кардан лозим нест: барои ҳама кор мекунад.'],
  ['Next: fix what the reason says and send it again.', 'Дальше: исправьте то, что указано в причине, и отправьте снова.', 'Keyingi qadam: sababda yozilganini tuzatib, qayta yuboring.', 'Қадами оянда: он чиро, ки дар сабаб гуфта шудааст, ислоҳ карда, дубора фиристед.'],
  ['Next: send a corrected one. This one can no longer be used.', 'Дальше: отправьте исправленный вариант. Этот больше использовать нельзя.', 'Keyingi qadam: tuzatilganini yuboring. Bunisidan endi foydalanib boʻlmaydi.', 'Қадами оянда: нусхаи ислоҳшударо фиристед. Инашро дигар истифода бурдан мумкин нест.'],
  ['Next: fix what the reason says, then contact an administrator.', 'Дальше: исправьте то, что указано в причине, и напишите администратору.', 'Keyingi qadam: sababda yozilganini tuzatib, administratorga murojaat qiling.', 'Қадами оянда: он чиро, ки дар сабаб гуфта шудааст, ислоҳ карда, ба администратор муроҷиат кунед.'],
  ['Sent for review {date}.', 'Отправлено на проверку {date}.', 'Tekshiruvga yuborilgan: {date}.', 'Ба санҷиш фиристода шуд: {date}.'],
  ['Decided {date}.', 'Решение принято {date}.', 'Qaror qabul qilingan: {date}.', 'Қарор қабул шуд: {date}.'],
  ['Approval withdrawn: {reason}', 'Одобрение отозвано: {reason}', 'Tasdiq qaytarib olindi: {reason}', 'Тасдиқ бозпас гирифта шуд: {reason}'],
  ['Correct and send again', 'Исправить и отправить снова', 'Tuzatib, qayta yuborish', 'Ислоҳ карда, дубора фиристодан'],
  ['You are correcting a refused text.', 'Вы исправляете отклонённый текст.', 'Siz rad etilgan matnni tuzatyapsiz.', 'Шумо матни радшударо ислоҳ мекунед.'],
  ['Write a new one instead', 'Написать новый', 'Oʻrniga yangisini yozish', 'Ба ҷояш нав навиштан'],
]

export default rowsCatalog(rows)
