import requests
import time
import pandas as pd

API_KEY = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"

BASE_URL = 'https://buyer-chat-api.wildberries.ru/api/v1/seller/events'

headers = {
    'Authorization': API_KEY
}

params = {}
all_events = []

while True:
    response = requests.get(BASE_URL, headers=headers, params=params)
    
    if response.status_code != 200:
        print(f"Ошибка запроса: {response.status_code} - {response.text}")
        break

    data = response.json()

    result = data.get('result', {})
    events = result.get('events', [])
    total_events = result.get('totalEvents', 0)

    all_events.extend(events)

    print(f"Получено событий: {len(events)}, осталось: {total_events}")

    if total_events == 0:
        break

    next_timestamp = result.get('next')
    if not next_timestamp:
        break

    # Пауза, чтобы не превысить лимит в 10 запросов в 10 секунд
    time.sleep(1)

    params['next'] = next_timestamp


rows = []
for event in all_events:
    row = {
        'eventID': event.get('eventID'),
        'eventType': event.get('eventType'),
        'chatID': event.get('chatID'),
        'addTime': event.get('addTime'),
        'sender': event.get('sender'),
        'clientName': event.get('clientName', None),
        'clientID': event.get('clientID', None),
        'text': None,
        'price': None,
        'refund_action': None,
        'attachments_files': [],
        'attachments_images': [],
    }

    if event.get('eventType') == 'message':
        message = event.get('message', {})
        row['text'] = message.get('text')

        # attachments
        attachments = message.get('attachments', {})
        files = attachments.get('files', [])
        images = attachments.get('images', [])
        row['attachments_files'] = [f['url'] for f in files]
        row['attachments_images'] = [img['url'] for img in images]

    elif event.get('eventType') == 'refund':
        refund = event.get('refund', {})
        row['refund_action'] = refund.get('actionType')
        row['price'] = refund.get('price')

    rows.append(row)

df = pd.DataFrame(rows)

# === Сохранение в файл (опционально) ===
df.to_excel('chat_events.xlsx', index=False)

# Теперь all_events содержит все события
print(f"Всего получено событий: {len(all_events)}")
