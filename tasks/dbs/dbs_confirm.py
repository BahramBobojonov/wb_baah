import requests

def confirm_order(order_id, api_key):
    """
    Переводит сборочное задание в статус 'на сборке' (confirm).

    Args:
        order_id (int): ID сборочного задания.
        api_key (str): Ключ API для авторизации.

    Returns:
        Response: Объект ответа от API.
    """
    url = f"https://marketplace-api.wildberries.ru/api/v3/dbs/orders/{order_id}/confirm"
    headers = {
        "Authorization": api_key,
        "Content-Type": "application/json"
    }

    response = requests.patch(url, headers=headers)
    return response

# Пример использования
if __name__ == "__main__":
    order_id = 3221990272  # Замените на фактический orderId
    api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"


    response = confirm_order(order_id, api_key)
    if response.status_code == 200:
        print("Order successfully moved to 'confirm' status.")
    else:
        print(f"Failed to confirm order. Status code: {response.status_code}, Response: {response.text}")
