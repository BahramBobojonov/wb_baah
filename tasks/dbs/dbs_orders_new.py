import requests
import pandas as pd 
from datetime import datetime

def get_new_assembly_orders(api_key):
    """
    Fetches a list of new assembly orders from the Wildberries Marketplace API.

    Args:
        api_key (str): Your API key for authentication.

    Returns:
        dict: Response data from the API.
    """
    url = "https://marketplace-api.wildberries.ru/api/v3/dbs/orders/new"
    headers = {
        "Authorization": api_key
    }

    try:
        response = requests.get(url, headers=headers)
        response.raise_for_status()  # Raise an HTTPError for bad responses (4xx and 5xx)
        return response.json()
    except requests.exceptions.HTTPError as http_err:
        print(f"HTTP error occurred: {http_err}")
    except Exception as err:
        print(f"An error occurred: {err}")

# Example usage:
# Replace 'your_api_key_here' with your actual API key
api_key = "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjQxMTE4djEiLCJ0eXAiOiJKV1QifQ.eyJlbnQiOjEsImV4cCI6MTc0OTE1NzU0NiwiaWQiOiIwMTkzOTYxMS03Mzc0LTdhNGMtODE0ZS05OTY4MGYzMzNiYTciLCJpaWQiOjE5MDEwNDMzLCJvaWQiOjM1Nzc3NywicyI6NzkzNCwic2lkIjoiOWZiZjRiOWYtZTAwYi00OTQ3LWJjNWMtOTM4NTdlOGI1NmZjIiwidCI6ZmFsc2UsInVpZCI6MTkwMTA0MzN9.0CjvnepwaMxo0dyq_r5v-7rR4UZTU7OiI7Fp0VapFAZ5nHiN8How-FNRvtpqTznu6JDuK5TcWhULaC2deIt1ZQ"
orders = get_new_assembly_orders(api_key)
if orders:
    print(orders)
    df = pd.DataFrame(orders['orders'])

for order in orders['orders']:
    print(order['id'])

    def get_order_statuses(api_key, order_ids):
        """
        Fetches the statuses of assembly orders from the Wildberries Marketplace API.

        Args:
            api_key (str): Your API key for authentication.
            order_ids (list): List of order IDs to fetch statuses for.

        Returns:
            dict: Response data from the API.
        """
        url = "https://marketplace-api.wildberries.ru/api/v3/dbs/orders/status"
        headers = {
            "Authorization": api_key,
            "Content-Type": "application/json"
        }
        payload = {"orders": order_ids}

        try:
            response = requests.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as http_err:
            print(f"HTTP error occurred: {http_err}")
        except Exception as err:
            print(f"An error occurred: {err}")

    # Fetch order IDs
    order_ids = [order['id'] for order in orders['orders']]

    # Get statuses for the orders
    statuses = get_order_statuses(api_key, order_ids)

    # Create a DataFrame for statuses
    if statuses and 'orders' in statuses:
        statuses_df = pd.DataFrame(statuses['orders'])
        # Join statuses with the original orders DataFrame
        result_df = df.merge(statuses_df, on='id', how='left')
        result_df['request_date'] = datetime.now()
        print(result_df)
    else:
        print("Failed to fetch statuses.")

result_df.to_excel('result_data.xlsx', index = False )


