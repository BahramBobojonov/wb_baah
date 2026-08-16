# Browser card.json resolver

Задача: получить реальный `basket-XX.wbbasket.ru/.../card.json` для списка `nm_id`.

Схема:

1. Открываем товарную страницу:

```text
https://www.wildberries.ru/catalog/<nm_id>/detail.aspx?targetUrl=MI
```

2. Слушаем Network браузера.
3. Забираем реальный запрос:

```text
https://basket-XX.wbbasket.ru/vol.../part.../<nm_id>/info/ru/card.json
```

4. Сохраняем:

```text
card_json_urls.csv
card_curls/wb_card_<nm_id>_curl.txt
raw_card_json/card_<nm_id>.json
missing_nm_ids.txt
```

## Почему нужен живой Chrome

В свежем headless-браузере WB часто открывает страницу `Почти готово...`, и фронт не делает запрос `card.json`.

Надежный режим: подключиться к обычному Chrome, где WB уже открывается нормально.

## Запуск через Chrome remote debugging

Закрой все окна Chrome, затем запусти Chrome с DevTools-портом:

```powershell
& "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" `
  --remote-debugging-port=9222 `
  --user-data-dir="$env:LOCALAPPDATA\Google\Chrome\User Data"
```

Если нужен конкретный профиль, добавь:

```powershell
  --profile-directory="Profile 7"
```

Открой `https://www.wildberries.ru`, пройди проверку, если она появится.

## Проверить пару карточек

```powershell
cd C:\Users\vivar\wb_baah\scripts\wb_competitor_intel

python resolve_card_json_urls_browser.py 230881388 881233138 `
  --cdp-url http://127.0.0.1:9222 `
  --wait-seconds 20 `
  --sleep-between 1
```

## Получить nm_id первой страницы выдачи и собрать card.json

Сначала собери выдачу без глубокого парсинга карточек:

```powershell
python run_wb_competitor_intel.py "Тюль под лен" `
  --curl-file "C:\Users\vivar\Downloads\wb_curl.txt" `
  --pages 1 `
  --top-n-cards 0 `
  --skip-cards `
  --skip-official `
  --output-dir "outputs\tul_len_page1"
```

Потом открой реальные карточки в браузере и поймай `card.json`:

```powershell
python resolve_card_json_urls_browser.py `
  --nm-file "outputs\tul_len_page1\public\serp_products.csv" `
  --limit 100 `
  --cdp-url http://127.0.0.1:9222 `
  --wait-seconds 20 `
  --sleep-between 1 `
  --output-dir "outputs\tul_len_page1_card_json_browser"
```
