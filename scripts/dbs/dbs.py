import requests

def mark_order_as_received(order_id, confirmation_code, api_key):
    """
    Marks an order as received by the customer.

    Args:
        order_id (int): The ID of the order.
        confirmation_code (str): The confirmation code provided to the customer.
        api_key (str): The API key for authorization.

    Returns:
        Response: The response object from the API call.
    """
    url = f"https://marketplace-api.wildberries.ru/api/v3/dbs/orders/{order_id}/receive"
    headers = {
        "Authorization": api_key,
        "Content-Type": "application/json"
    }
    payload = {
        "code": confirmation_code
    }

    response = requests.patch(url, headers=headers, json=payload)
    return response

# Example usage
if __name__ == "__main__":
    order_id = 3221758713  # Replace with the actual order ID
    confirmation_code = "99991"  # Replace with the actual confirmation code
    api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"


    response = mark_order_as_received(order_id, confirmation_code, api_key)

    print(response.status_code)
    print(response.text)
    if response.status_code == 200:
        print("Order marked as received successfully.")
    else:
        print(f"Failed to mark order as received. Status code: {response.status_code}, Response: {response.text}")