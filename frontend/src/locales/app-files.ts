import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: LocaleRow[] = [
  ['Files', 'Файлы', 'Fayllar', 'Файлҳо'],
  ['Storage', 'Хранилище', 'Xotira', 'Захира'],
  ['Downloads this month', 'Скачано за месяц', 'Shu oyda yuklab olingan', 'Боргирӣ дар ин моҳ'],
  ['Largest file', 'Самый большой файл', 'Eng katta fayl', 'Файли калонтарин'],
  ['Only apps hosted by 21ID can keep files.', 'Хранить файлы могут только приложения на хостинге 21ID.', 'Fayllarni faqat 21ID hostingidagi ilovalar saqlay oladi.', 'Танҳо барномаҳои хостинги 21ID метавонанд файл нигоҳ доранд.'],
  ['Lower limits stop new uploads and links; stored files stay.', 'Меньшие лимиты останавливают новые загрузки и ссылки; файлы остаются.', 'Kichikroq cheklovlar yangi yuklash va havolalarni toʻxtatadi; fayllar qoladi.', 'Маҳдудияти хурдтар боргузорӣ ва пайвандҳои навро қатъ мекунад; файлҳо мемонанд.'],
  ['This app may keep files', 'Приложению можно хранить файлы', 'Ilova fayl saqlashi mumkin', 'Барнома метавонад файл нигоҳ дорад'],
  ['Total storage, MB', 'Всего места, МБ', 'Jami joy, MB', 'Ҳамагӣ ҷой, МБ'],
  ['One file, MB', 'Один файл, МБ', 'Bitta fayl, MB', 'Як файл, МБ'],
  ['Downloads a month, MB', 'Скачивания в месяц, МБ', 'Oyiga yuklab olish, MB', 'Боргирӣ дар як моҳ, МБ'],
  ['Number of files', 'Число файлов', 'Fayllar soni', 'Шумораи файлҳо'],
  ['Files are off for this app. Ask a 21ID administrator to turn them on.', 'Файлы для этого приложения выключены. Попросите администратора 21ID включить их.', 'Bu ilova uchun fayllar oʻchirilgan. 21ID administratoridan yoqishni soʻrang.', 'Файлҳо барои ин барнома хомӯшанд. Аз маъмури 21ID фаъол карданро хоҳед.'],
  ['Files of all apps', 'Файлы всех приложений', 'Barcha ilovalarning fayllari', 'Файлҳои ҳамаи барномаҳо'],
  ['Month', 'Месяц', 'Oy', 'Моҳ'],
  ['By app', 'По приложениям', 'Ilovalar boʻyicha', 'Аз рӯи барномаҳо'],
  ['off', 'выключено', 'oʻchirilgan', 'хомӯш'],
  ['No app keeps files yet.', 'Пока ни одно приложение не хранит файлы.', 'Hozircha hech bir ilova fayl saqlamaydi.', 'Ҳоло ягон барнома файл нигоҳ намедорад.'],
]

export default rowsCatalog(rows)
