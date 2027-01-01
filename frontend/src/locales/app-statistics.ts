import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: readonly LocaleRow[] = [
  ['Statistics', 'Статистика', 'Statistika', 'Омор'],
  ['Period', 'Период', 'Davr', 'Давра'],
  ['{count} days', '{count} дн.', '{count} kun', '{count} рӯз'],
  ['Visits', 'Посещения', 'Tashriflar', 'Боздидҳо'],
  ['Unique students', 'Уникальные студенты', 'Noyob talabalar', 'Донишҷӯёни беназир'],
  ['fewer than 3', 'меньше 3', '3 tadan kam', 'камтар аз 3'],
  ['{delta} from the previous period', '{delta} к предыдущему периоду', 'Oldingi davrga nisbatan {delta}', '{delta} нисбат ба давраи қаблӣ'],
  ['No comparison', 'Сравнить не с чем', 'Solishtirish uchun maʼlumot yoʻq', 'Муқоиса имконнопазир'],
  ['By day', 'По дням', 'Kunlar boʻyicha', 'Аз рӯи рӯзҳо'],
  ['By hour of day', 'По часам суток', 'Sutka soatlari boʻyicha', 'Аз рӯи соатҳои шабонарӯз'],
  ['Visits and unique students by day', 'Посещения и уникальные студенты по дням', 'Kunlar boʻyicha tashriflar va noyob talabalar', 'Боздидҳо ва донишҷӯёни беназир аз рӯи рӯзҳо'],
  ['Visits by hour of day', 'Посещения по часам суток', 'Sutka soatlari boʻyicha tashriflar', 'Боздидҳо аз рӯи соатҳо'],
  ['Show as a table', 'Показать таблицей', 'Jadval koʻrinishida koʻrsatish', 'Ҳамчун ҷадвал нишон додан'],
  ['Hour', 'Час', 'Soat', 'Соат'],
  ['No visits in this period.', 'За этот период посещений нет.', 'Bu davrda tashriflar yoʻq.', 'Дар ин давра боздид нест.'],
  ['Counting started on the day statistics were released.', 'Подсчёт начался в день выхода статистики.', 'Hisob statistika ishga tushirilgan kundan boshlangan.', 'Ҳисоб аз рӯзи баромадани омор оғоз шуд.'],
  ['Counting started on the day statistics were released, {date}.', 'Подсчёт начался в день выхода статистики, {date}.', 'Hisob statistika ishga tushirilgan kundan boshlangan: {date}.', 'Ҳисоб аз рӯзи баромадани омор оғоз шуд: {date}.'],
  ['Shown once at least 3 students have visited on one day of this period, so that nobody can be followed by the hour.', 'Появится, когда в один из дней периода приложение посетят хотя бы 3 студента, чтобы ни за кем нельзя было следить по часам.', 'Davrning biror kunida kamida 3 talaba tashrif buyurgach koʻrsatiladi, toki hech kimni soatlar boʻyicha kuzatib boʻlmasin.', 'Вақте нишон дода мешавад, ки дар яке аз рӯзҳои давра ҳадди ақал 3 донишҷӯ ворид шавад, то касеро аз рӯи соат пайгирӣ накунанд.'],
  ['Visits by the owner and managers, not counted above: {count}', 'Посещения владельца и менеджеров, не учтённые выше: {count}', 'Ega va menejerlarning yuqorida hisoblanmagan tashriflari: {count}', 'Боздидҳои соҳиб ва мудирон, ки дар боло ҳисоб нашудаанд: {count}'],
  ['A visit is a signed-in student active in the app; a new one starts after 30 minutes without activity. Days and hours are Tashkent time.', 'Посещение — это вошедший студент, который пользуется приложением; новое начинается после 30 минут без активности. Дни и часы — по ташкентскому времени.', 'Tashrif — tizimga kirgan talabaning ilovadan foydalanishi; 30 daqiqa faollik boʻlmasa, yangisi boshlanadi. Kun va soatlar Toshkent vaqti boʻyicha.', 'Боздид — донишҷӯи воридшуда, ки барномаро истифода мебарад; пас аз 30 дақиқа бефаъолиятӣ боздиди нав оғоз мешавад. Рӯзу соат бо вақти Тошканд.'],
  ['Completed days only: today appears tomorrow. Days with fewer than 3 students are left out of the totals and the hours.', 'Только завершённые дни: сегодняшний появится завтра. Дни, когда было меньше 3 студентов, не входят в итоги и в часы.', 'Faqat tugagan kunlar: bugungisi ertaga koʻrinadi. 3 tadan kam talaba boʻlgan kunlar jami va soatlarga kirmaydi.', 'Танҳо рӯзҳои анҷомёфта: имрӯза фардо пайдо мешавад. Рӯзҳое, ки камтар аз 3 донишҷӯ буд, ба ҷамъ ва соатҳо дохил намешаванд.'],
  ['A new student had no visit in the 35 days before.', 'Новый студент — тот, кто не заходил предыдущие 35 дней.', 'Yangi talaba — oldingi 35 kunda tashrif buyurmagan talaba.', 'Донишҷӯи нав — касе, ки дар 35 рӯзи пеш боздид накардааст.'],
  ['Over 90 days, a student who returns after more than 35 days is counted again.', 'За 90 дней студент, вернувшийся после перерыва более 35 дней, считается ещё раз.', '90 kunlik davrda 35 kundan ortiq tanaffusdan keyin qaytgan talaba yana sanaladi.', 'Дар 90 рӯз донишҷӯе, ки пас аз зиёда аз 35 рӯз бармегардад, аз нав ҳисоб мешавад.'],
]

export default rowsCatalog(rows)
