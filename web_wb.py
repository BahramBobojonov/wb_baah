import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

# === Настройки профиля ===
user_data_dir = r"C:\Users\vivar\AppData\Local\Google\Chrome\User Data"
profile_dir = "Profile 3"

# === Опции Chrome ===
chrome_options = Options()
chrome_options.add_argument(f"user-data-dir={user_data_dir}")
chrome_options.add_argument(f"profile-directory={profile_dir}")
chrome_options.add_argument("--disable-blink-features=AutomationControlled")
chrome_options.add_argument("--disable-extensions")
chrome_options.add_argument("--disable-plugins")
chrome_options.add_argument("--disable-images")  # опционально, ускоряет загрузку
chrome_options.add_argument("--no-sandbox")
chrome_options.add_argument("--disable-dev-shm-usage")
chrome_options.add_argument("--disable-gpu")
chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
chrome_options.add_experimental_option('useAutomationExtension', False)
chrome_options.add_argument("--disable-blink-features")

# Запуск драйвера
driver = webdriver.Chrome(
    service=Service(ChromeDriverManager().install()),
    options=chrome_options
)

# === Скрытие WebDriver на уровне CDP ===
driver.execute_cdp_cmd('Page.addScriptToEvaluateOnNewDocument', {
    'source': '''
        delete navigator.__proto__.webdriver;
        window.chrome = { runtime: {} };
        Object.defineProperty(navigator, 'permissions', {
            get: () => undefined
        });
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5],
        });
        Object.defineProperty(navigator, 'languages', {
            get: () => ['ru-RU', 'ru']
        });
        const originalQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (parameters) => (
            parameters.name === 'notifications' ?
            Promise.resolve({ state: Notification.permission }) :
            originalQuery(parameters)
        );
    '''
})

# === Переход на сайт ===
print("Загружаем страницу...")
driver.get("https://seller.wildberries.ru/")

# Ждём загрузки
time.sleep(8)

# Проверка результата
current_url = driver.current_url
page_source = driver.page_source[:200]  # первые 200 символов

print(f"Текущий URL: {current_url}")
if "enable JavaScript" in page_source:
    print("❌ Сайт заблокировал загрузку (обнаружена автоматизация).")
else:
    print("✅ Страница, вероятно, загружена успешно.")

input("Нажмите Enter для завершения...")