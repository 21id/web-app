import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: LocaleRow[] = [
  ['Add your photo', 'Добавьте фото', 'Rasmingizni qoʻshing', 'Акси худро илова кунед'],
  ['It helps other students recognise you.', 'Так другим студентам проще вас узнать.', 'Boshqa talabalar sizni osonroq taniydi.', 'Донишҷӯёни дигар шуморо осонтар мешиносанд.'],
  ['Check your name', 'Проверьте имя', 'Ismingizni tekshiring', 'Номи худро санҷед'],
  ['It is printed on your student card.', 'Оно печатается на студенческой карте.', 'U talaba kartasiga yoziladi.', 'Он дар корти донишҷӯӣ навишта мешавад.'],
  ['Leave empty if you have none', 'Оставьте пустым, если нет', 'Boʻlmasa, boʻsh qoldiring', 'Агар надошта бошед, холӣ монед'],
  ['How can students reach you?', 'Как с вами связаться?', 'Talabalar siz bilan qanday bogʻlanadi?', 'Донишҷӯён бо шумо чӣ гуна тамос гиранд?'],
  ['You decide what they see.', 'Вы решаете, что они увидят.', 'Ular nimani koʻrishini siz hal qilasiz.', 'Шумо муайян мекунед, ки онҳо чиро мебинанд.'],
  ['Sign in faster next time', 'В следующий раз входите быстрее', 'Keyingi safar tezroq kiring', 'Дафъаи оянда тезтар ворид шавед'],
  ['Set up what suits you. You can do it later in Security.', 'Настройте, что вам удобно. Это можно сделать и позже в разделе «Защита».', 'Oʻzingizga qulayini sozlang. Keyinroq «Xavfsizlik» boʻlimida ham qilishingiz mumkin.', 'Он чи қулай аст, танзим кунед. Баъдтар низ дар «Амният» карда метавонед.'],
  ['You’re all set', 'Всё готово', 'Hammasi tayyor', 'Ҳама чиз тайёр'],
  ['Change any of this later in your profile.', 'Всё это можно изменить позже в профиле.', 'Bularning hammasini keyin profilda oʻzgartirishingiz mumkin.', 'Ҳамаи инро баъдтар дар профил иваз кардан мумкин аст.'],
  ['Skip setup', 'Пропустить настройку', 'Sozlashni oʻtkazib yuborish', 'Гузаштани танзим'],
  ['Setup progress', 'Ход настройки', 'Sozlash jarayoni', 'Рафти танзим'],
  ['Start using 21ID', 'Начать пользоваться 21ID', '21ID dan foydalanishni boshlash', 'Оғози истифодаи 21ID'],
  ['Preferences', 'Основные', 'Asosiy', 'Асосӣ'],
  ['Edit contacts', 'Изменить контакты', 'Kontaktlarni tahrirlash', 'Таҳрири тамосҳо'],
  ['Sign-in and security', 'Вход и защита', 'Kirish va xavfsizlik', 'Воридшавӣ ва амният'],
  ['Not set up', 'Не настроено', 'Sozlanmagan', 'Танзим нашудааст'],
  ['Set up. You can sign in with your face.', 'Настроено. Можно входить по лицу.', 'Sozlangan. Yuzingiz bilan kirishingiz mumkin.', 'Танзим шудааст. Бо чеҳра ворид шуда метавонед.'],
  ['Added: {count}', 'Добавлено: {count}', 'Qoʻshilgan: {count}', 'Илова шудааст: {count}'],
  ['Signed in: {count}', 'Выполнен вход: {count}', 'Kirilgan: {count}', 'Ворид шудаанд: {count}'],
  ['Not linked', 'Не привязан', 'Ulanmagan', 'Пайваст нашудааст'],
  ['Language, theme, accounts and apps', 'Язык, тема, аккаунты и приложения', 'Til, mavzu, akkauntlar va ilovalar', 'Забон, намуд, аккаунтҳо ва барномаҳо'],
  ['Campus, wave and tribe come from School 21 and cannot be changed here.', 'Кампус, волна и племя приходят из Школы 21, здесь их изменить нельзя.', 'Kampus, oqim va qabila School 21 dan keladi, bu yerda oʻzgartirib boʻlmaydi.', 'Кампус, мавҷ ва қабила аз School 21 меоянд ва дар ин ҷо иваз намешаванд.'],
  ['You already have 8 linked accounts. Remove one first.', 'Уже привязано 8 аккаунтов. Сначала удалите один.', 'Allaqachon 8 ta akkaunt ulangan. Avval bittasini oʻchiring.', 'Аллакай 8 аккаунт пайваст аст. Аввал якеро нест кунед.'],
  ['The sign-in took too long or was already used. Try again.', 'Вход занял слишком много времени или уже использован. Попробуйте снова.', 'Kirish juda uzoq davom etdi yoki allaqachon ishlatilgan. Qayta urinib koʻring.', 'Воридшавӣ хеле тӯл кашид ё аллакай истифода шудааст. Аз нав кӯшиш кунед.'],
  ['Sign-in was cancelled. No account was added.', 'Вход отменён. Аккаунт не добавлен.', 'Kirish bekor qilindi. Akkaunt qoʻshilmadi.', 'Воридшавӣ бекор шуд. Аккаунт илова нашуд.'],
  ['Sign-in is not answering right now. Try again later.', 'Вход сейчас не отвечает. Попробуйте позже.', 'Kirish xizmati hozir javob bermayapti. Keyinroq urinib koʻring.', 'Ҳоло хидмати воридшавӣ ҷавоб намедиҳад. Баъдтар кӯшиш кунед.'],
  ['The account was not added. Try again.', 'Аккаунт не добавлен. Попробуйте снова.', 'Akkaunt qoʻshilmadi. Qayta urinib koʻring.', 'Аккаунт илова нашуд. Аз нав кӯшиш кунед.'],
  ['Sign in with your device’s screen lock or fingerprint.', 'Входите с помощью блокировки экрана или отпечатка пальца.', 'Qurilma qulfi yoki barmoq izi bilan kiring.', 'Бо қулфи экран ё изи ангушт ворид шавед.'],
  ['Look at the camera instead of waiting for a code.', 'Посмотрите в камеру вместо ожидания кода.', 'Kod kutish oʻrniga kameraga qarang.', 'Ба ҷои интизори рамз ба камера нигаред.'],
]

export default rowsCatalog(rows)
