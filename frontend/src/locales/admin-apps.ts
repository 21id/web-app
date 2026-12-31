import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: readonly LocaleRow[] = [
  ['Waiting for review', 'Ждут проверки', 'Tekshiruvni kutmoqda', 'Санҷишро интизоранд'],
  ['Catalogue', 'Каталог', 'Katalog', 'Феҳрист'],
  ['The longest wait is at the top. Open a row to read it and decide.', 'Сверху то, что ждёт дольше всех. Откройте строку, чтобы прочитать и решить.', 'Eng koʻp kutgani yuqorida. Oʻqib, qaror qilish uchun qatorni oching.', 'Дар боло он чизест, ки дарозтар аз ҳама интизор аст. Барои хондан ва қарор додан сатрро кушоед.'],
  ['What to review', 'Что проверить', 'Nimani tekshirish kerak', 'Чиро бояд санҷид'],
  ['Everything', 'Всё', 'Hammasi', 'Ҳама'],
  ['Waiting since', 'Ждёт с', 'Kutmoqda', 'Интизор аз'],
  ['Unknown app', 'Неизвестное приложение', 'Nomaʼlum ilova', 'Барномаи номаълум'],
  ['Date not recorded', 'Дата не записана', 'Sana yozilmagan', 'Сана сабт нашудааст'],
  ['New app', 'Новое приложение', 'Yangi ilova', 'Барномаи нав'],
  ['Change of an app', 'Изменение приложения', 'Ilova oʻzgarishi', 'Тағйири барнома'],
  ['New mini-app', 'Новое мини-приложение', 'Yangi mini-ilova', 'Мини-барномаи нав'],
  ['Change of a mini-app', 'Изменение мини-приложения', 'Mini-ilova oʻzgarishi', 'Тағйири мини-барнома'],
  ['Action for other apps', 'Действие для других приложений', 'Boshqa ilovalar uchun amal', 'Амал барои барномаҳои дигар'],
  ['Widget', 'Виджет', 'Vidjet', 'Виҷет'],
  ['Message text', 'Текст сообщения', 'Xabar matni', 'Матни паём'],
  ['No custom actions', 'Своих действий нет', 'Oʻz amallari yoʻq', 'Амалҳои худӣ нест'],
  ['Sign-in only', 'Только вход', 'Faqat kirish', 'Танҳо воридшавӣ'],
  ['What it is', 'Что это', 'Bu nima', 'Ин чист'],
  ['Signs students in', 'Вход для студентов', 'Talabalar kirishi uchun', 'Барои воридшавии донишҷӯён'],
  ['With open reports', 'С открытыми жалобами', 'Ochiq shikoyatlari bor', 'Бо шикоятҳои кушода'],
  ['Access', 'Доступ', 'Ruxsat', 'Дастрасӣ'],
  ['Sensitive data', 'Чувствительные данные', 'Nozik maʼlumotlar', 'Маълумоти ҳассос'],
  ['Special permission from an administrator', 'Особое разрешение администратора', 'Administratorning maxsus ruxsati', 'Иҷозати махсуси администратор'],
  ['Apps: {count}', 'Приложений: {count}', 'Ilovalar: {count}', 'Барномаҳо: {count}'],
  ['No apps match these filters.', 'По этим фильтрам приложений нет.', 'Bu filtrlarga mos ilova yoʻq.', 'Аз рӯи ин филтрҳо барнома нест.'],
  ['Administration and support without a School 21 login', 'Администрация и поддержка без логина School 21', 'School 21 loginisiz maʼmuriyat va yordam xizmati', 'Маъмурият ва дастгирӣ бе логини School 21'],
  ['Find an app, its permissions, messages, reports and history', 'Найти приложение, его права, сообщения, жалобы и историю', 'Ilovani, uning ruxsatlari, xabarlari, shikoyatlari va tarixini topish', 'Ёфтани барнома, иҷозатҳо, паёмҳо, шикоятҳо ва таърихи он'],
  ['New apps, changes, mini-apps, widgets, actions and notification texts', 'Новые приложения, изменения, мини-приложения, виджеты, действия и тексты уведомлений', 'Yangi ilovalar, oʻzgarishlar, mini-ilovalar, vidjetlar, amallar va bildirishnoma matnlari', 'Барномаҳои нав, тағйирот, мини-барномаҳо, виҷетҳо, амалҳо ва матнҳои огоҳинома'],
  ['The order of mini-apps students see', 'Порядок мини-приложений для студентов', 'Talabalar koʻradigan mini-ilovalar tartibi', 'Тартиби мини-барномаҳо барои донишҷӯён'],
  ['Students see mini-apps in this order. Hidden ones keep their place.', 'Студенты видят мини-приложения в этом порядке. Скрытые сохраняют своё место.', 'Talabalar mini-ilovalarni shu tartibda koʻradi. Yashirilganlari oʻz oʻrnida qoladi.', 'Донишҷӯён мини-барномаҳоро бо ҳамин тартиб мебинанд. Пинҳоншудаҳо ҷойи худро нигоҳ медоранд.'],
]

export default rowsCatalog(rows)
