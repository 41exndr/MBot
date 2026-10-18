from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from pathlib import Path

def inspect_page():
    print("Buscando el puntito azul de 'No leído'...")
    options = Options()
    base_dir = Path(__file__).resolve().parent.parent
    service = Service(
        executable_path=str(base_dir / "geckodriver.exe"),
        service_args=["--marionette-port", "2828", "--connect-existing"]
    )
    driver = webdriver.Firefox(service=service, options=options)
    
    # 1. Buscar el texto "No leído" o "Unread" en cualquier parte de la página
    xpath_texto = "//*[contains(text(), 'No leído') or contains(text(), 'Unread') or contains(@aria-label, 'No leído') or contains(@aria-label, 'Unread')]"
    elements = driver.find_elements(By.XPATH, xpath_texto)
    print(f"Se encontraron {len(elements)} elementos que dicen 'No leído'.")
    
    for i, el in enumerate(elements):
        print(f"\n--- Elemento {i+1} ---")
        print(f"Tag: {el.tag_name}")
        print(f"Texto: {el.text}")
        print(f"Aria-label: {el.get_attribute('aria-label')}")
        print(f"Clases: {el.get_attribute('class')}")
        print(f"HTML: {el.get_attribute('outerHTML')[:200]}...")
        
        # Intentar buscar si pertenece a un chat
        try:
            a_tag = el.find_element(By.XPATH, "./ancestor::a[contains(@href, '/messages/t/')]")
            print("-> ¡Este elemento SÍ pertenece a un enlace de chat!")
        except:
            print("-> No pertenece a un enlace de chat.")

if __name__ == "__main__":
    inspect_page()