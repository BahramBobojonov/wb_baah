import requests

def get_client_info(order_ids, api_key):
    """
    Получает информацию о покупателях по списку ID сборочных заданий.

    Args:
        order_ids (list of int): Список ID заказов.
        api_key (str): API ключ для авторизации.

    Returns:
        Response: Ответ от API Wildberries.
    """
    url = "https://marketplace-api.wildberries.ru/api/v3/dbs/orders/client"
    headers = {
        "Authorization": api_key,
        "Content-Type": "application/json"
    }
    payload = {
        "orders": order_ids
    }

    response = requests.post(url, headers=headers, json=payload)
    return response

# Пример использования
if __name__ == "__main__":
    order_ids = [3221990272]  # Замените на актуальные ID заказов
    api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"

    response = get_client_info(order_ids, api_key)
    if response.status_code == 200:
        print(response.text)
        print("Информация о покупателе получена:")
        print(response.json())
    else:
        print(f"Ошибка получения информации. Код: {response.status_code}, Ответ: {response.text}")

import pandas as pd
pd.DataFrame(response.json()).to_excel('client_data.xlsx', index= False)
