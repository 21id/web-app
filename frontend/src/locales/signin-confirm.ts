import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: readonly LocaleRow[] = [
  ['Open Telegram and tap this number in the 21ID bot.', 'Откройте Telegram и нажмите это число в боте 21ID.', 'Telegramni oching va 21ID botida shu raqamni bosing.', 'Telegram-ро кушоед ва ин рақамро дар боти 21ID пахш кунед.'],
  ['Waiting for your approval…', 'Ждём вашего подтверждения…', 'Tasdiqlashingiz kutilmoqda…', 'Тасдиқи шуморо интизорем…'],
  ['Approve in Telegram', 'Подтвердить в Telegram', 'Telegramda tasdiqlash', 'Тасдиқ дар Telegram'],
  ['Code from the 21ID bot', 'Код от бота 21ID', '21ID botidan kod', 'Рамз аз боти 21ID'],
  ['It was not approved. Try again.', 'Не подтверждено. Попробуйте ещё раз.', 'Tasdiqlanmadi. Qayta urinib koʻring.', 'Тасдиқ нашуд. Боз кӯшиш кунед.'],
  ['That code did not work.', 'Этот код не подошёл.', 'Bu kod toʻgʻri kelmadi.', 'Ин рамз мувофиқ наомад.'],
  ['There is no way to confirm here. Connect Telegram or add a passkey in Security.', 'Здесь нечем подтвердить. Подключите Telegram или добавьте ключ доступа в разделе «Безопасность».', 'Bu yerda tasdiqlash usuli yoʻq. Xavfsizlik boʻlimida Telegramni ulang yoki passkey qoʻshing.', 'Дар ин ҷо роҳи тасдиқ нест. Дар бахши Амният Telegram-ро пайваст кунед ё passkey илова кунед.'],
  ['Put your face in the circle, then follow the head movements.', 'Поместите лицо в круг и повторяйте движения головой.', 'Yuzingizni doiraga joylang va bosh harakatlarini takrorlang.', 'Чеҳраро дар доира ҷойгир кунед ва ҳаракатҳои сарро иҷро кунед.'],
  ['Command line logins', 'Входы из командной строки', 'Buyruq qatoridan kirishlar', 'Воридшавиҳо аз сатри фармон'],
  ['Computers where the 21ID CLI is signed in. Each login lasts 30 days.', 'Компьютеры, где выполнен вход в 21ID CLI. Вход действует 30 дней.', '21ID CLI ga kirilgan kompyuterlar. Har bir kirish 30 kun amal qiladi.', 'Компютерҳое, ки дар онҳо ба 21ID CLI ворид шудаанд. Воридшавӣ 30 рӯз амал мекунад.'],
  ['Unnamed computer', 'Компьютер без названия', 'Nomsiz kompyuter', 'Компютери беном'],
  ['End login', 'Завершить вход', 'Kirishni tugatish', 'Қатъи воридшавӣ'],
  ['Browsers known to Face ID', 'Браузеры, известные Face ID', 'Face ID taniydigan brauzerlar', 'Браузерҳои шиносои Face ID'],
  ['Here your face alone signs you in, even after you sign out.', 'Здесь для входа достаточно лица, даже после выхода.', 'Bu yerda chiqqaningizdan keyin ham kirish uchun yuzingizning oʻzi yetarli.', 'Дар ин ҷо ҳатто пас аз баромадан танҳо чеҳра барои воридшавӣ кифоя аст.'],
  ['Forget', 'Забыть', 'Unutish', 'Фаромӯш кардан'],
  ['The sign-in was not approved in Telegram.', 'Вход не подтверждён в Telegram.', 'Kirish Telegramda tasdiqlanmadi.', 'Воридшавӣ дар Telegram тасдиқ нашуд.'],
  ['On a new device Face ID needs Telegram. Use another way to sign in.', 'На новом устройстве для Face ID нужен Telegram. Войдите другим способом.', 'Yangi qurilmada Face ID uchun Telegram kerak. Boshqa usulda kiring.', 'Дар дастгоҳи нав барои Face ID Telegram лозим аст. Бо роҳи дигар ворид шавед.'],
  ['This request has expired. Start again.', 'Запрос истёк. Начните заново.', 'Soʻrov muddati tugadi. Qaytadan boshlang.', 'Мӯҳлати дархост гузашт. Аз нав оғоз кунед.'],
  ['Confirming in Telegram is unavailable.', 'Подтверждение в Telegram сейчас недоступно.', 'Telegramda tasdiqlash hozir ishlamayapti.', 'Тасдиқ дар Telegram ҳоло дастнорас аст.'],
  ['This account has no Telegram connected.', 'К этому аккаунту не привязан Telegram.', 'Bu akkauntga Telegram ulanmagan.', 'Ба ин аккаунт Telegram пайваст нест.'],
  ['Confirm in Telegram or with a passkey.', 'Подтвердите в Telegram или ключом доступа.', 'Telegramda yoki kirish kaliti bilan tasdiqlang.', 'Дар Telegram ё бо калиди дастрасӣ тасдиқ кунед.'],
  ['Face alone signs in at screens', 'На экранах входить только по лицу', 'Ekranlarda faqat yuz bilan kirish', 'Дар экранҳо танҳо бо чеҳра ворид шудан'],
  ['Off: the student also approves in Telegram. Only turn it on if you accept that a printed photo can pass.', 'Выключено: студент ещё подтверждает вход в Telegram. Включайте, только если согласны, что распечатанное фото может пройти.', 'Oʻchiq: talaba Telegramda ham tasdiqlaydi. Bosma fotosurat oʻtib ketishi mumkinligiga rozi boʻlsangizgina yoqing.', 'Хомӯш: донишҷӯ дар Telegram низ тасдиқ мекунад. Танҳо агар розӣ бошед, ки акси чопшуда гузашта метавонад, фаъол кунед.'],
  ['In a simulation a tilted printed photo passed 8 of 20 times. Real spoofs were not tested.', 'В симуляции наклоняемая распечатка прошла 8 раз из 20. Настоящие подделки не проверялись.', 'Simulyatsiyada qiyshaytirilgan bosma fotosurat 20 tadan 8 marta oʻtdi. Haqiqiy soxtalashtirishlar sinalmagan.', 'Дар симулятсия акси чопшудаи хамшуда 8 маротиба аз 20 гузашт. Қалбакиҳои воқеӣ санҷида нашудаанд.'],
]

export default rowsCatalog(rows)
