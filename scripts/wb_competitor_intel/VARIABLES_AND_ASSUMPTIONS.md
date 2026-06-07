# Variables And Assumptions

Цель проекта: по поисковому запросу собрать полный слой сырых данных для конкурентного анализа, товарной матрицы, региональной логистики, рекламы, SEO, отзывов и будущей экономики входа в нишу.

## Что нужно передавать руками

### `--curl-file`

Нужен почти всегда для публичной выдачи WB.

Лучший источник: DevTools Network, запрос вида:

```text
https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search...
```

Почему это ручной вход: WB привязывает антибот-cookie к браузерному контексту, IP и времени жизни. Если curl взят с главной страницы или карточки, cookies могут выглядеть свежими, но search API все равно вернет `498`.

### `--wb-token` или `$env:WB_API_TOKEN`

Нужен для официальных методов WB. Базовая расшифровка `wh` теперь берется из публичного `stores-data.json`, поэтому токен не обязателен только ради названий складов:

- `official/wb_warehouses.csv`;
- `official/promotion_count.csv`;
- `official/tariffs_box.csv`;
- `official/content_cards.csv`;
- `official/prices_goods.csv`.

Если токена нет или не хватает scopes, сбор публичных данных не падает. Ошибка пишется в `official/official_api_errors.csv`.

### `--warehouses-csv`

Дополнительная альтернатива для складов. Нужен, если хочешь заменить или уточнить публичный `stores-data.json`.

Минимально полезные поля:

```csv
id,name,city,address,latitude,longitude
```

Критично поле `id`, потому что оно сопоставляется с `wh` из выдачи. Координаты желательны: с ними привязка к PVZ точнее.

### `--dest` / `--dest-file`

Теперь это не обязательный вход. Если их нет, скрипт берет `dest` из curl-файла. Если и там нет `dest`, используется seed-регион Москва:

```text
Москва seed = -1257786
```

Это не финальный регион анализа, а стартовая разведка, чтобы увидеть первые `wh` в выдаче.

### `--auto-dest-from-top-warehouses`

Включает основной сценарий без ручного выбора регионов:

1. стартовая выдача;
2. топ 5-7 складов из `wh`;
3. расшифровка складов через публичный `stores-data.json`, token или `--warehouses-csv`;
4. поиск ближайшего PVZ из `all-poo-fr-v12.json`;
5. повторный сбор выдачи по найденным `dest`.

### `--pvz-file`

Публичный справочник PVZ:

```text
https://static-basket-01.wbbasket.ru/vol0/data/all-poo-fr-v12.json
```

По умолчанию скрипт пытается использовать локальный кеш:

```text
C:\Users\vivar\wb_baah\scripts\wb_search_auto_cookies\output\all-poo-fr-v12.json
```

Если файла нет, скачает его из `--pvz-url`.

### `--stores-file`

Публичный справочник складов:

```text
https://static-basket-01.wbbasket.ru/vol0/data/stores-data.json
```

По умолчанию скрипт пытается использовать локальный кеш:

```text
C:\Users\vivar\wb_baah\scripts\wb_search_auto_cookies\output\stores-data.json
```

Если файла нет, скачает его из `--stores-url`. Этот слой расшифровывает `wh` в `wh_name`, `wh_city`, `wh_type`, `wh_isWb`, `wh_country`.

## Где сейчас есть допущения

### `wh -> dest` это приближение

`wh` в выдаче — склад. `dest` — регион/зона доставки. WB не отдает публичную таблицу “склад равен dest”. Поэтому автологика строит практическое сопоставление:

```text
wh из выдачи -> справочник склада -> ближайший PVZ -> dest этого PVZ
```

Точность можно контролировать по `public/auto_warehouse_dests.csv`, особенно по `match_distance_km`.

### Первый seed-регион нужен

Чтобы найти топ склады, надо сначала получить хоть какую-то выдачу. Поэтому seed-дестинация не костыль, а разведочный шаг. После него скрипт сам расширяет регионы через топовые склады.

### Supplier endpoint иногда 403

Публичный endpoint поставщика может возвращать `403` вне настоящего браузерного контекста. Это не ломает сбор SERP, SEO, отзывов и карточек. Ошибки сохраняются в `collection_errors.csv`.

### Реклама определяется из публичной выдачи

Флаг рекламной карточки считается из поля:

```text
viewFlags & 64
```

Поле `viewFlags` приходит в `public/serp_products.csv` из метода `u-search`. Публичная выдача дает факт рекламы и позицию. Бюджеты, ставки, кампании и детальная статистика берутся только из официальных рекламных API владельца кабинета.

### Отзывы и SEO берутся по карточкам из топа

`--top-n-cards` ограничивает, сколько карточек проваливается в deep parsing. Чем выше значение, тем глубже анализ, но тем дольше сбор.

### `--feedback-limit`

Ограничивает количество отзывов на `imt_id`. Для поиска УТП и болей обычно хватает 200-500, для полноценной NLP-аналитики можно повышать.

### Sleep-параметры

`--sleep-pages`, `--sleep-queries`, `--sleep-cards` нужны, чтобы не дергать WB слишком резко. Для локального теста можно ставить `0`, для нормального сбора лучше оставить задержки.

## Рекомендуемый рабочий запуск

```powershell
cd C:\Users\vivar\wb_baah\scripts\wb_competitor_intel

$env:WB_API_TOKEN="вставь_токен_WB"

python run_wb_competitor_intel.py `
  --queries-file examples\queries.txt `
  --curl-file "C:\Users\vivar\Downloads\wb_curl.txt" `
  --pages 3 `
  --top-n-cards 20 `
  --feedback-limit 300 `
  --auto-dest-from-top-warehouses `
  --top-warehouse-dests 7
```

Если токена нет, но есть CSV складов:

```powershell
python run_wb_competitor_intel.py "тюль под лен" `
  --curl-file "C:\Users\vivar\Downloads\wb_curl.txt" `
  --warehouses-csv "C:\path\to\wb_warehouses.csv" `
  --skip-official `
  --auto-dest-from-top-warehouses `
  --top-warehouse-dests 7
```
