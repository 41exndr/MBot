import random
import time
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.common.exceptions import TimeoutException

def human_delay(min_s: float = 1.5, max_s: float = 4.0) -> None:
    """Pausa de tiempo aleatoria para simular comportamiento humano."""
    if random.random() < 0.1:
        time.sleep(random.uniform(6.0, 12.0))
    else:
        time.sleep(random.uniform(min_s, max_s))

def human_type(element, text: str) -> None:
    """Escribe en un elemento simulando la velocidad y errores de un humano."""
    for char in text:
        element.send_keys(char)
        base_delay = random.uniform(0.05, 0.18)
        if random.random() < 0.03:
            base_delay += random.uniform(0.3, 0.6)
        time.sleep(base_delay)
        
        if random.random() < 0.01 and char.isalpha():
            typo = random.choice("abcdefghijklmnopqrstuvwxyz")
            element.send_keys(typo)
            time.sleep(random.uniform(0.1, 0.2))
            element.send_keys(Keys.BACKSPACE)
            time.sleep(random.uniform(0.1, 0.2))
    time.sleep(random.uniform(0.5, 1.0))

def get_unread_threads(driver: WebDriver) -> list:
    """Busca hilos no leídos usando variantes en inglés y español."""
    # XPath robusto que busca cualquier texto o atributo que indique no leído
    xpath_indicator = (
        "//*["
        "contains(text(), 'Unread') or "
        "contains(text(), 'No leído') or "
        "contains(text(), 'No leidos') or "
        "contains(@aria-label, 'Unread') or "
        "contains(@aria-label, 'No leído') or "
        "contains(@aria-label, 'No leidos')"
        "]"
    )
    try:
        indicators = driver.find_elements(By.XPATH, xpath_indicator)
        threads = []
        for ind in indicators:
            try:
                # Subimos en el DOM hasta encontrar el enlace principal del chat
                parent_link = ind.find_element(By.XPATH, "./ancestor::a[contains(@href, '/messages/t/')]")
                if parent_link not in threads and parent_link.is_displayed():
                    threads.append(parent_link)
            except Exception:
                continue
        return threads
    except Exception:
        return []

def reply_to_thread(driver: WebDriver, thread_element, messages: list[str]) -> bool:
    """Abre un chat (si es necesario) y envía una lista de mensajes separados."""
    try:
        if thread_element is not None:
            thread_element.click()
            human_delay(2.0, 4.0)
        
        # Buscamos la caja de texto editable
        textbox_xpath = "//div[@contenteditable='true' and @role='textbox']"
        textbox = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, textbox_xpath))
        )
        
        textbox.click()
        human_delay(0.5, 1.5)
        
        for i, msg in enumerate(messages):
            human_type(textbox, msg)
            human_delay(0.5, 1.0)
            textbox.send_keys(Keys.ENTER)
            
            # Si no es el último mensaje, hacemos una pausa antes del siguiente
            if i < len(messages) - 1:
                human_delay(2.5, 5.0)
                
        human_delay(2.0, 4.0)
        return True
    except TimeoutException:
        print("Error: No se encontró el campo de texto en el chat.")
        return False
    except Exception as e:
        print(f"Error al interactuar con el chat: {e}")
        return False