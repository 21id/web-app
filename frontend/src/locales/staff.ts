import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

/** What an account without a School 21 login is called; it says nothing about rights. */
export const staffLabels = { adm: 'Administration', sup: 'Support' } as const

const rows: LocaleRow[] = [
  ['Support', 'Поддержка', 'Yordam xizmati', 'Дастгирӣ'],
  ['Staff accounts', 'Служебные аккаунты', 'Xizmat akkauntlari', 'Аккаунтҳои хизматӣ'],
  ['For people without a School 21 login. These accounts have no School 21 data and no admin rights.', 'Для людей без логина School 21. У этих аккаунтов нет данных School 21 и прав администратора.', 'School 21 logini yoʻq odamlar uchun. Bu akkauntlarda School 21 maʼlumotlari ham, administrator huquqlari ham yoʻq.', 'Барои одамоне, ки логини School 21 надоранд. Ин аккаунтҳо маълумоти School 21 ва ҳуқуқи администратор надоранд.'],
  ['New staff account', 'Новый служебный аккаунт', 'Yangi xizmat akkaunti', 'Аккаунти нави хизматӣ'],
  ['Search staff accounts', 'Поиск служебных аккаунтов', 'Xizmat akkauntlarini qidirish', 'Ҷустуҷӯи аккаунтҳои хизматӣ'],
  ['Nickname or name', 'Никнейм или имя', 'Taxallus yoki ism', 'Тахаллус ё ном'],
  ['No staff accounts yet', 'Служебных аккаунтов пока нет', 'Hozircha xizmat akkauntlari yoʻq', 'Ҳанӯз аккаунти хизматӣ нест'],
  ['No matching staff accounts', 'Подходящих аккаунтов нет', 'Mos akkauntlar topilmadi', 'Аккаунти мувофиқ ёфт нашуд'],
  ['2 to 20 lowercase letters or digits', 'От 2 до 20 строчных латинских букв или цифр', '2 tadan 20 tagacha kichik lotin harfi yoki raqam', 'Аз 2 то 20 ҳарфи хурди лотинӣ ё рақам'],
  ['The nickname cannot be changed later.', 'Никнейм потом изменить нельзя.', 'Taxallusni keyin oʻzgartirib boʻlmaydi.', 'Тахаллусро баъдан иваз кардан мумкин нест.'],
  ['This nickname is taken. Choose another one.', 'Этот никнейм занят. Выберите другой.', 'Bu taxallus band. Boshqasini tanlang.', 'Ин тахаллус банд аст. Дигарашро интихоб кунед.'],
  ['Surname (optional)', 'Фамилия (необязательно)', 'Familiya (ixtiyoriy)', 'Насаб (ихтиёрӣ)'],
  ['Create account', 'Создать аккаунт', 'Akkaunt yaratish', 'Сохтани аккаунт'],
  ['Telegram is linked', 'Telegram привязан', 'Telegram ulangan', 'Telegram пайваст аст'],
  ['Waiting for the first sign-in. The link works until {date}.', 'Ждёт первого входа. Ссылка действует до {date}.', 'Birinchi kirish kutilmoqda. Havola {date} gacha ishlaydi.', 'Воридшавии аввал интизор аст. Пайванд то {date} амал мекунад.'],
  ['Telegram is not linked and there is no working link. Create a new one.', 'Telegram не привязан, рабочей ссылки нет. Создайте новую.', 'Telegram ulanmagan va ishlaydigan havola yoʻq. Yangisini yarating.', 'Telegram пайваст нест ва пайванди коршоям нест. Навашро созед.'],
  ['New link', 'Новая ссылка', 'Yangi havola', 'Пайванди нав'],
  ['Telegram lost', 'Потерян Telegram', 'Telegram yoʻqolgan', 'Telegram гум шуд'],
  ['Delete the account', 'Удалить аккаунт', 'Akkauntni oʻchirib tashlash', 'Нест кардани ҳисоб'],
  ['Telegram is not linked. To give this person a new link, press “Telegram lost”.', 'Telegram не привязан. Чтобы выдать новую ссылку, нажмите «Потерян Telegram».', 'Telegram ulanmagan. Yangi havola berish uchun «Telegram yoʻqolgan» tugmasini bosing.', 'Telegram пайваст нест. Барои додани пайванди нав «Telegram гум шуд»-ро пахш кунед.'],
  ['Edit name', 'Изменить имя', 'Ismni oʻzgartirish', 'Иваз кардани ном'],
  ['Create a new link for {nickname}? The previous link stops working.', 'Создать новую ссылку для {nickname}? Прежняя перестанет работать.', '{nickname} uchun yangi havola yaratilsinmi? Avvalgisi ishlamay qoladi.', 'Барои {nickname} пайванди нав сохта шавад? Пайванди пештара аз кор мемонад.'],
  ['Create link', 'Создать ссылку', 'Havola yaratish', 'Сохтани пайванд'],
  ['Only when {nickname} can no longer use the linked Telegram account. That Telegram is unlinked at once, passkeys are removed and every session of the account ends. Nobody can sign in until the new link is opened.', 'Только если {nickname} больше не может пользоваться привязанным Telegram. Этот Telegram сразу отвяжется, ключи доступа удалятся, все сеансы аккаунта завершатся. Войти нельзя, пока не откроют новую ссылку.', 'Faqat {nickname} ulangan Telegramdan endi foydalana olmasa. Bu Telegram darhol uziladi, passkeylar oʻchiriladi va akkauntning barcha seanslari tugaydi. Yangi havola ochilmaguncha kirib boʻlmaydi.', 'Танҳо агар {nickname} дигар Telegram-и пайвастро истифода бурда натавонад. Ин Telegram дарҳол ҷудо мешавад, passkey-ҳо нест мешаванд ва ҳамаи сеансҳои аккаунт хотима меёбанд. То кушодани пайванди нав ворид шудан мумкин нест.'],
  ['Make sure the request really comes from this person: whoever opens the new link gets the account.', 'Убедитесь, что просит именно этот человек: кто откроет новую ссылку, тот получит аккаунт.', 'Soʻrov aynan shu odamdan ekaniga ishonch hosil qiling: yangi havolani kim ochsa, akkaunt oʻshaniki boʻladi.', 'Боварӣ ҳосил кунед, ки дархост аз худи ҳамин шахс аст: ҳар кӣ пайванди навро кушояд, аккаунт аз они ӯ мешавад.'],
  ['Unlink Telegram and create a link', 'Отвязать Telegram и создать ссылку', 'Telegramni uzish va havola yaratish', 'Ҷудо кардани Telegram ва сохтани пайванд'],
  ['Invitation link for {nickname}', 'Ссылка-приглашение для {nickname}', '{nickname} uchun taklif havolasi', 'Пайванди даъват барои {nickname}'],
  ['Copy the link now. It is shown only once.', 'Скопируйте ссылку сейчас. Она показывается только один раз.', 'Havolani hozir nusxalang. U faqat bir marta koʻrsatiladi.', 'Пайвандро ҳозир нусха кунед. Он танҳо як бор нишон дода мешавад.'],
  ['Send it privately to this person only.', 'Отправьте её лично и только этому человеку.', 'Uni shaxsan va faqat shu odamga yuboring.', 'Онро шахсан ва танҳо ба ҳамин шахс фиристед.'],
  ['They open it in their own Telegram and press Start.', 'Человек открывает её в своём Telegram и нажимает «Старт».', 'U havolani oʻz Telegramida ochib, Start tugmasini bosadi.', 'Ӯ онро дар Telegram-и худ мекушояд ва Start-ро пахш мекунад.'],
  ['After that they sign in to 21ID with Telegram or with the nickname {nickname}. No email is needed.', 'После этого он входит в 21ID через Telegram или по никнейму {nickname}. Почта не нужна.', 'Shundan keyin u 21ID’ga Telegram orqali yoki {nickname} taxallusi bilan kiradi. Pochta kerak emas.', 'Пас аз ин ӯ ба 21ID бо Telegram ё бо тахаллуси {nickname} ворид мешавад. Почта лозим нест.'],
  ['The link works once, until {date}. If it is lost, create a new one.', 'Ссылка сработает один раз, до {date}. Если потеряется, создайте новую.', 'Havola bir marta, {date} gacha ishlaydi. Yoʻqolsa, yangisini yarating.', 'Пайванд як бор, то {date} кор мекунад. Агар гум шавад, навашро созед.'],
  ['The account is erased after 7 days. Its owner can sign in and cancel until then; no email is sent.', 'Аккаунт будет стёрт через 7 дней. До этого владелец может войти и отменить удаление; письмо не отправляется.', 'Akkaunt 7 kundan keyin oʻchiriladi. Ungacha egasi kirib, bekor qilishi mumkin; xat yuborilmaydi.', 'Аккаунт пас аз 7 рӯз нест мешавад. То он вақт соҳибаш метавонад ворид шуда бекор кунад; мактуб фиристода намешавад.'],
  ['Deletion of {nickname} is scheduled.', 'Удаление {nickname} запланировано.', '{nickname} akkauntini oʻchirish rejalashtirildi.', 'Несткунии {nickname} ба нақша гирифта шуд.'],
  ['This account has no school email, so no code can be sent.', 'У этого аккаунта нет школьной почты, поэтому код отправить нельзя.', 'Bu akkauntda maktab pochtasi yoʻq, shuning uchun kod yuborib boʻlmaydi.', 'Ин аккаунт почтаи мактабӣ надорад, бинобар ин рамз фиристодан мумкин нест.'],
  ['Staff accounts have no School 21 data or student card.', 'У служебных аккаунтов нет данных School 21 и карты студента.', 'Xizmat akkauntlarida School 21 maʼlumotlari va talaba kartasi yoʻq.', 'Аккаунтҳои хизматӣ маълумоти School 21 ва корти донишҷӯ надоранд.'],
  ['This is not a staff account.', 'Это не служебный аккаунт.', 'Bu xizmat akkaunti emas.', 'Ин аккаунти хизматӣ нест.'],
  ['Telegram is already linked. Reload the page.', 'Telegram уже привязан. Обновите страницу.', 'Telegram allaqachon ulangan. Sahifani yangilang.', 'Telegram аллакай пайваст аст. Саҳифаро нав кунед.'],
  ['Open 21ID in a browser and confirm with Telegram or a passkey.', 'Откройте 21ID в браузере и подтвердите через Telegram или ключ доступа.', '21ID’ni brauzerda oching va Telegram yoki passkey bilan tasdiqlang.', '21ID-ро дар браузер кушоед ва бо Telegram ё passkey тасдиқ кунед.'],
  ['Deletes your 21ID account and the data you gave 21ID.', 'Удаляет ваш аккаунт 21ID и данные, которые вы передали 21ID.', '21ID akkauntingizni va 21ID’ga bergan maʼlumotlaringizni oʻchiradi.', 'Аккаунти 21ID-и шумо ва маълумоти ба 21ID додаатонро нест мекунад.'],
  ['It helps people recognise you.', 'Так людям проще вас узнать.', 'Odamlar sizni osonroq taniydi.', 'Одамон шуморо осонтар мешиносанд.'],
  ['It is shown in your profile and to apps you allow.', 'Оно видно в профиле и приложениям, которым вы разрешите.', 'U profilingizda va siz ruxsat bergan ilovalarda koʻrinadi.', 'Он дар профили шумо ва ба барномаҳое, ки иҷозат медиҳед, намоён аст.'],
]

export default rowsCatalog(rows)
