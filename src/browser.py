from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service

def attach_to_existing_firefox(geckodriver_path: str = "geckodriver", port: int = 2828) -> webdriver.Firefox:
    """Se conecta a la instancia de Firefox que esté escuchando en el puerto Marionette indicado."""
    options = Options()
    
    service = Service(
        executable_path=geckodriver_path,
        service_args=["--marionette-port", str(port), "--connect-existing"]
    )
    
    try:
        driver = webdriver.Firefox(service=service, options=options)
        print(f"Conexión establecida con Firefox en el puerto {port}.")
        return driver
    except Exception as e:
        print(f"Error: No se pudo conectar a Firefox. Verifique que el navegador esté abierto con Marionette.\nDetalle: {e}")
        raise