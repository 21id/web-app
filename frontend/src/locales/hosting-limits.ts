import { rowsCatalog } from '../locale-rows'
import type { LocaleRow } from '../locale-rows'

const rows: LocaleRow[] = [
  ['Hosting', 'Хостинг', 'Hosting', 'Хостинг'],
  ['Database size, MB', 'Размер базы данных, МБ', 'Maʼlumotlar bazasi hajmi, MB', 'Андозаи пойгоҳи маълумот, МБ'],
  ['Containers of this owner at once', 'Контейнеры этого владельца одновременно', 'Shu egasining bir vaqtdagi konteynerlari', 'Контейнерҳои ин соҳиб дар як вақт'],
  ['Keep a place for this app', 'Держать место для этого приложения', 'Bu ilova uchun joy saqlash', 'Барои ин барнома ҷой нигоҳ доштан'],
  ['Tell this app who is a global administrator', 'Сообщать приложению, кто глобальный администратор', 'Ilovaga kim global administrator ekanini bildirish', 'Ба барнома гуфтан, ки кӣ маъмури глобалӣ аст'],
]

export default rowsCatalog(rows)
