import requests
import time
import pandas as pd

def get_all_chat_events(api_key):
    """
    Получает список всех событий чатов с покупателями и возвращает DataFrame.
    """
    url = "https://buyer-chat-api.wildberries.ru/api/v1/seller/events"
    headers = {
        "Authorization": api_key
    }

    all_events = []
    next_param = None
    request_counter = 0

    while True:
        params = {}
        if next_param is not None:
            params['next'] = next_param

        print(f"\n📡 Запрос #{request_counter + 1}")
        response = requests.get(url, headers=headers, params=params)
        print("HTTP-статус:", response.status_code)

        try:
            response_data = response.json()
        except Exception as e:
            print("❌ Ошибка при разборе JSON:", e)
            print("Текст ответа:", response.text)
            break

        if response.status_code != 200:
            print("❌ Запрос завершился с ошибкой.")
            break

        result = response_data.get("result", {})
        events = result.get("events", [])
        total_events = result.get("totalEvents", len(events))
        next_param = result.get("next")

        print(f"✅ Получено событий: {len(events)} | Следующий next: {next_param}")

        all_events.extend(events)

        if total_events == 0 or not next_param:
            break

        request_counter += 1
        if request_counter >= 10:
            print("⚠️ Достигнут лимит 10 запросов.")
            break

        time.sleep(1)

    return all_events

def flatten_event(event):
    """
    Преобразует одно событие в плоский словарь для DataFrame.
    """
    base = {
        "chatID": event.get("chatID"),
        "eventID": event.get("eventID"),
        "eventType": event.get("eventType"),
        "sender": event.get("sender"),
        "clientID": event.get("clientID"),
        "clientName": event.get("clientName"),
        "addTime": event.get("addTime"),
        "source": event.get("source"),
        "isNewChat": event.get("isNewChat", False),
    }

    if "message" in event:
        message = event["message"]
        base["message_text"] = message.get("text")
        
        attachments = message.get("attachments", {})
        good_card = attachments.get("goodCard", {})
        base["good_nmID"] = good_card.get("nmID")
        base["good_price"] = good_card.get("price")
        base["good_statusID"] = good_card.get("statusID")
        
        files = attachments.get("files", [])
        base["file_count"] = len(files)
        if files:
            base["file_name"] = files[0].get("name")
            base["file_url"] = files[0].get("url")
        
        images = attachments.get("images", [])
        base["image_count"] = len(images)
        if images:
            base["image_url"] = images[0].get("url")
    
    if "refund" in event:
        refund = event["refund"]
        base["refund_price"] = refund.get("price")
        base["refund_currency"] = refund.get("priceCurrency")
        base["refund_actionType"] = refund.get("actionType")
    
    return base

# Пример использования
if __name__ == "__main__":
    api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"


    events = get_all_chat_events(api_key)
    print(f"\n🎉 Всего получено событий: {len(events)}")

    flat_data = [flatten_event(e) for e in events]
    df = pd.DataFrame(flat_data)
    df.to_excel('chat_events.xlsx')
    print("\n📊 Первые 5 строк DataFrame:")
    print(df.head())

    # Можно сохранить в файл:
    # df.to_csv("wb_chat_events.csv", index=False)
