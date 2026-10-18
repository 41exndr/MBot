import json
import random
from pathlib import Path
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from browser import attach_to_existing_firefox
from catalog import load_catalog, find_product
from messenger import get_unread_threads, reply_to_thread, human_delay

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATE_FILE = DATA_DIR / "replied_state.json"
CATALOG_FILE = DATA_DIR / "products.yaml"
GECKODRIVER_PATH = str(BASE_DIR / "geckodriver.exe")

def load_state() -> set[str]:
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    return set()

def save_state(state: set[str]) -> None:
    STATE_FILE.write_text(json.dumps(list(state), ensure_ascii=False, indent=2), encoding="utf-8")

def main():
    print("Iniciando MBot...")
    
    DATA_DIR.mkdir(exist_ok=True)
    
    catalog = load_catalog(str(CATALOG_FILE))
    if not catalog:
        print(f"Error: El catálogo está vacío o no se pudo cargar desde {CATALOG_FILE}")
        return

    replied_state = load_state()
    
    try:
        driver = attach_to_existing_firefox(GECKODRIVER_PATH)
    except Exception:
        return

    cycle = 1
    while True:
        print(f"\n[Ciclo {cycle}] Buscando mensajes no leídos...")
        
        threads = get_unread_threads(driver)
        
        if not threads:
            print("Sin mensajes nuevos. Esperando...")
            human_delay(20.0, 45.0)
            cycle += 1
            continue
            
        thread = random.choice(threads)
        
        try:
            # Abrimos el chat
            thread.click()
            human_delay(2.0, 4.0)
            
            # Extraemos el nombre del contacto / título del chat
            textbox = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located((By.XPATH, "//div[@contenteditable='true' and @role='textbox']"))
            )
            contact_name = textbox.get_attribute("aria-label").replace("Write to ", "").replace("Escribe a ", "")
            thread_id = contact_name.strip()
            print(f"Revisando chat de: {thread_id}")
            
        except Exception:
            print("No se pudo leer el nombre del contacto. Saltando...")
            human_delay(5.0, 10.0)
            cycle += 1
            continue

        if thread_id in replied_state:
            print("Este chat ya fue respondido recientemente.")
            human_delay(10.0, 20.0)
            cycle += 1
            continue

        # --- LÓGICA CORREGIDA ---
        # 1. Buscar primero en el título del chat (ej. "Carlos · Pantalla CarPlay")
        product = find_product(thread_id, catalog)
        
        # 2. Si no se encontró en el título, buscar en los mensajes del cuerpo
        if not product:
            try:
                # Intentamos buscar solo en el área principal del chat
                chat_container = driver.find_element(By.XPATH, "//div[@role='main']")
                page_text = chat_container.text
            except:
                # Si falla, leemos la página entera
                page_text = driver.find_element(By.TAG_NAME, "body").text
            
            product = find_product(page_text, catalog)

        # --- ENVIAR RESPUESTA ---
        if product:
            print(f"Producto detectado: {product.nombre} (${product.precio_usd})")
            
            reply_messages = product.render_replies() 
            print(f"Enviando {len(reply_messages)} mensajes...")
            
            if reply_to_thread(driver, None, reply_messages):
                replied_state.add(thread_id)
                save_state(replied_state)
                print("Respuesta enviada correctamente.")
        else:
            print("No se detectó ningún producto de tu catálogo en este chat.")
            replied_state.add(thread_id)
            save_state(replied_state)

        human_delay(30.0, 90.0)
        cycle += 1

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nEjecución detenida por el usuario.")