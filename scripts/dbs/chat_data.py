import requests

def get_seller_chats(api_key):
    """
    Получает список всех чатов продавца на Wildberries.

    Args:
        api_key (str): API ключ для авторизации.

    Returns:
        Response: Ответ от API с данными чатов.
    """
    url = "https://buyer-chat-api.wildberries.ru/api/v1/seller/chats"
    headers = {
        "Authorization": api_key
    }

    response = requests.get(url, headers=headers)
    return response

# Пример использования
if __name__ == "__main__":
    api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"


    response = get_seller_chats(api_key)
    if response.status_code == 200:
        print("Список чатов успешно получен:")
        print(response.json())
    else:
        print(f"Ошибка получения чатов. Код: {response.status_code}, Ответ: {response.text}")

import pandas as pd

pd.DataFrame(response.json()['result']).to_excel('chat_data.xlsx')