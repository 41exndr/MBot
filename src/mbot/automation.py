"""Automatización de Firefox para leer y enviar mensajes de Marketplace.

Todo ocurre en el Firefox con el perfil de automatización de MBot. La app nunca
escribe una contraseña: si Facebook pide iniciar sesión, hay que hacerlo una vez
en esa ventana.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    StaleElementReferenceException,
    WebDriverException,
)
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from . import config

log = logging.getLogger(__name__)

_MESSAGE_SENT_RE = re.compile(
    r"^(?:Enter,\s*)?Message sent .*? by ([^:]*?): ([\s\S]*)$"
)
_SYSTEM_MESSAGE_PHRASES = (
    "started this chat",
    "if you plan to meetup in person",
    "messages and calls are secured with end-to-end encryption",
    "this chat is now end-to-end encrypted",
    "you can now rate each other",
    "people may rate one another",
    "let people know if you've sold your item",
    "let people know if you've sold this item",
    "your item is now marked as sold",
    "is waiting for your response",
    "is waiting for you",
    "inició este chat",
    "inicio este chat",
    "si planeas reunirte en persona",
    "los mensajes y las llamadas están cifrados",
    "este chat ahora está cifrado",
    "ahora puedes calificar",
    "las personas pueden calificarse",
    "avísale a las personas si vendiste",
    "está esperando tu respuesta",
    "esta esperando tu respuesta",
    "te está esperando",
    "te esta esperando",
)
_TYPE_SEND_BUTTON_LABELS = {
    "press enter to send",
    "presiona enter para enviar",
    "presionar enter para enviar",
    "pulsa enter para enviar",
    "pulsa intro para enviar",
    "intro para enviar",
}
_HAS_TITLE_SPLIT_RE = re.compile(r"\s+[·•]\s+")
_AGE_ARIA_RE = re.compile(
    r"(?:about\s+)?(\d+|an?|one)\s+(second|minute|hour|day|week|month|year)s?\s+ago",
    re.IGNORECASE,
)
_AGE_SHORT_RE = re.compile(r"(\d+)\s*(mo|min|m|h|d|w)\b", re.IGNORECASE)
_AGE_UNITS = {
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86400,
    "week": 7 * 86400,
    "month": 30 * 86400,
    "year": 365 * 86400,
    "mo": 30 * 86400,
    "min": 60,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 7 * 86400,
}


class AutomationError(RuntimeError):
    """Error esperable de la automatización."""


class NeedsLogin(AutomationError):
    pass


class CheckpointDetected(AutomationError):
    pass


class ManualActionRequired(AutomationError):
    pass


class ThreadLoadError(AutomationError):
    pass


class SendError(AutomationError):
    def __init__(self, message: str, *, partial: bool = False) -> None:
        super().__init__(message)
        self.partial = partial


class ThreadChanged(AutomationError):
    """La conversación cambió mientras se preparaba un envío."""

    def __init__(self, message: str, snapshot: Any = None) -> None:
        super().__init__(message)
        self.snapshot = snapshot


@dataclass
class ThreadSnapshot:
    href: str
    title: str
    contact_name: str
    listing_title: str
    messages: list[dict[str, Any]]
    last_message: dict[str, Any] | None
    last_incoming: dict[str, Any] | None
    fingerprint: str | None
    started_chat_seen: bool = False
    raw_message_count: int = 0
    senders_confident: bool = True


# ---------------------------------------------------------------------------
# Firefox / Selenium
# ---------------------------------------------------------------------------

def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def find_firefox() -> str | None:
    env = os.environ.get("MBOT_FIREFOX_EXE")
    if env and Path(env).exists():
        return env
    if platform.system() == "Windows":
        candidates = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
            / "Mozilla Firefox" / "firefox.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Mozilla Firefox" / "firefox.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Mozilla Firefox" / "firefox.exe",
        ]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate)
        found = shutil.which("firefox")
        return found
    if platform.system() == "Darwin":
        for candidate in (
            "/Applications/Firefox.app/Contents/MacOS/firefox",
            str(Path.home() / "Applications/Firefox.app/Contents/MacOS/firefox"),
        ):
            if Path(candidate).exists():
                return candidate
    return shutil.which("firefox")


def launch_firefox(profile_dir: Path, port: int, wait_seconds: float = 35.0) -> None:
    if port_open(port):
        return
    firefox = find_firefox()
    if not firefox:
        raise AutomationError(
            "No se encontró Firefox. Instálalo o define MBOT_FIREFOX_EXE con la ruta del ejecutable."
        )
    profile_dir.mkdir(parents=True, exist_ok=True)
    args = [
        firefox,
        "-no-remote",
        "-marionette",
        "-start-debugger-server",
        str(port),
        "-profile",
        str(profile_dir),
    ]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if platform.system() == "Windows":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **kwargs)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if port_open(port):
            return
        if proc.poll() is not None:
            raise AutomationError(
                "Firefox se cerró al iniciar el perfil de automatización. "
                "¿Está el perfil abierto en otra ventana? Cierra esa ventana e intenta de nuevo."
            )
        time.sleep(0.5)
    raise AutomationError(
        f"Firefox no abrió el puerto de automatización {port}. "
        "Puedes iniciarlo manualmente con scripts/launch_firefox.bat y volver a intentar."
    )


def attach_to_firefox(port: int, geckodriver_path: Path) -> webdriver.Firefox:
    options = Options()
    service = Service(
        executable_path=str(geckodriver_path),
        service_args=["--marionette-port", str(port), "--connect-existing"],
    )
    driver = webdriver.Firefox(service=service, options=options)
    return driver


# ---------------------------------------------------------------------------
# JavaScript de la interfaz de Messenger
# ---------------------------------------------------------------------------

_JS_FIND_MARKETPLACE_FOLDER = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const rows = [...document.querySelectorAll('div[role="row"]')];
  for (const row of rows) {
    if (!isVisible(row)) continue;
    const text = (row.innerText || '').trim();
    if (!/^Marketplace(\n|$)/.test(text)) continue;
    if (row.querySelector('a[href*="/messages/t/"]')) continue;
    if (row.querySelector('a[href*="/messages/e2ee/t/"]')) continue;
    const btn = row.querySelector('div[role="button"]');
    if (!btn) continue;
    const pressed = btn.getAttribute('aria-pressed');
    btn.click();
    return JSON.stringify({found: true, selected: pressed === 'true'});
  }
  return JSON.stringify({found: false, selected: false});
})()
"""

_JS_SELECT_TAB = r"""
return ((names) => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const wanted = names.map(n => n.toLowerCase());
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  for (const tab of tabs) {
    if (!isVisible(tab)) continue;
    const text = (tab.innerText || '').trim().toLowerCase();
    const rect = tab.getBoundingClientRect();
    if (!text || !wanted.includes(text)) continue;
    if (rect.width <= 0 || rect.left > 400) continue;
    const selected = tab.getAttribute('aria-selected') === 'true';
    if (!selected) tab.click();
    return JSON.stringify({found: true, selected});
  }
  return JSON.stringify({found: false, selected: false});
})(arguments[0])
"""

_JS_LIST_THREADS = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const links = [...document.querySelectorAll(
    'div[role="row"] a[href*="/messages/t/"], div[role="row"] a[href*="/messages/e2ee/t/"]'
  )];
  const seen = new Set();
  const out = [];
  for (const a of links) {
    const href = a.getAttribute('href') || '';
    if (!href || seen.has(href)) continue;
    const row = a.closest('div[role="row"]') || a;
    if (!isVisible(a) || !isVisible(row)) continue;
    seen.add(href);
    const rowText = (row.innerText || '').replace(/\u202f/g, ' ').trim();
    const lines = rowText.split('\n').map(x => x.trim()).filter(Boolean);
    const title = lines.length ? lines[0] : '';
    const abbr = row.querySelector('abbr');
    out.push({
      href: href,
      url: a.href,
      title: title,
      text: rowText.slice(0, 600),
      unread: /unread message|no leído|no leido|mensaje no leído/i.test(rowText),
      time_text: abbr ? (abbr.innerText || '').trim() : '',
      time_aria: abbr ? (abbr.getAttribute('aria-label') || '') : '',
    });
  }
  return JSON.stringify(out);
})()
"""

_JS_VIEW_INFO = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const tabs = [...document.querySelectorAll('[role="tab"]')]
    .filter(el => isVisible(el) && (el.innerText || '').trim() &&
                   el.getBoundingClientRect().left < 400)
    .map(el => ({
      text: (el.innerText || '').trim(),
      selected: el.getAttribute('aria-selected') === 'true',
    }));
  let folderRow = false;
  for (const row of document.querySelectorAll('div[role="row"]')) {
    if (!isVisible(row)) continue;
    const text = (row.innerText || '').trim();
    if (!/^Marketplace(\n|$)/.test(text)) continue;
    if (row.querySelector('a[href*="/messages/t/"]')) continue;
    if (row.querySelector('a[href*="/messages/e2ee/t/"]')) continue;
    folderRow = true;
    break;
  }
  const folderHeading = [...document.querySelectorAll('h1, h2, h3')].some(
    el => isVisible(el) && (el.innerText || '').trim() === 'Marketplace'
  );
  const visibleThreadRows = [...document.querySelectorAll('div[role="row"]')].filter(row => {
    if (!isVisible(row)) return false;
    return !!(row.querySelector('a[href*="/messages/t/"]') ||
              row.querySelector('a[href*="/messages/e2ee/t/"]'));
  }).length;
  return JSON.stringify({
    tabs: tabs,
    folderRow: folderRow,
    folderHeading: folderHeading,
    visibleThreadRows: visibleThreadRows,
    main: tabs.length > 0,
    folder: folderHeading || (tabs.length === 0 && visibleThreadRows > 0),
  });
})()
"""

_JS_SCROLL_SIDEBAR_TOP = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const rows = [...document.querySelectorAll('div[role="row"]')].filter(isVisible);
  for (const row of rows) {
    let current = row.parentElement;
    while (current) {
      const style = window.getComputedStyle(current);
      if (/(auto|scroll)/.test(style.overflowY) && current.scrollHeight > current.clientHeight + 4) {
        current.scrollTop = 0;
        return true;
      }
      current = current.parentElement;
    }
  }
  return false;
})()
"""

_JS_SCROLL_SIDEBAR_STEP = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    try {
      if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0;
  };
  const rows = [...document.querySelectorAll('div[role="row"]')].filter(isVisible);
  for (const row of rows) {
    let current = row.parentElement;
    while (current) {
      const style = window.getComputedStyle(current);
      if (/(auto|scroll)/.test(style.overflowY) && current.scrollHeight > current.clientHeight + 4) {
        const max = current.scrollHeight - current.clientHeight;
        const next = Math.min(current.scrollTop + current.clientHeight * 0.8, max);
        current.scrollTop = next;
        return JSON.stringify({
          top: Math.round(current.scrollTop),
          height: current.clientHeight,
          total: current.scrollHeight,
          atBottom: current.scrollTop >= max - 4,
        });
      }
      current = current.parentElement;
    }
  }
  return null;
})()
"""

_JS_EXTRACT_THREAD = r"""
return (() => {
  const doc = document;
  const main = doc.querySelector('div[role="main"]') || doc;
  const headings = [...main.querySelectorAll('h1, h2, h3')]
    .map(el => (el.innerText || '').trim())
    .filter(Boolean);

  const messageLabels = [];
  const buttons = [...main.querySelectorAll('[role="article"] [role="button"][aria-label]')];
  for (const b of buttons) {
    const label = b.getAttribute('aria-label') || '';
    if (label.includes('Message sent')) messageLabels.push(label);
  }
  if (!messageLabels.length) {
    // Respaldo por si Facebook deja de usar role=article para los mensajes.
    for (const b of main.querySelectorAll('[role="button"][aria-label]')) {
      const label = b.getAttribute('aria-label') || '';
      if (label.includes('Message sent')) messageLabels.push(label);
    }
  }

  let composers = [...doc.querySelectorAll('div[contenteditable="true"][role="textbox"]')];
  const composer = composers.find(el =>
    /^(Write to |Escribe a )/i.test(el.getAttribute('aria-label') || '')
  ) || composers[composers.length - 1] || null;

  const fileInputs = [...doc.querySelectorAll('input[type="file"]')];

  return JSON.stringify({
    url: location.href,
    headings,
    messageLabels,
    composerAria: composer ? (composer.getAttribute('aria-label') || '') : null,
    composerText: composer ? (composer.innerText || '') : null,
    hasComposer: !!composer,
    hasFileInput: fileInputs.length > 0,
  });
})()
"""

_JS_BLOCKERS = r"""
return (() => {
  const isVisible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return r.width > 0 && r.height > 0 && style.display !== 'none' &&
           style.visibility !== 'hidden' && style.opacity !== '0';
  };
  const loginInput = document.querySelector(
    'input[name="pass"], input[name="email"], input#email, input#pass, input[type="password"]'
  );
  if (loginInput && isVisible(loginInput)) return 'login';

  const dialogs = [...document.querySelectorAll('div[role="dialog"]')].filter(isVisible);
  for (const dialog of dialogs) {
    const text = (dialog.innerText || '').toLowerCase();
    if ((text.includes('pin') &&
         (text.includes('restore') || text.includes('chat history') ||
          text.includes('enter your pin') || text.includes('end-to-end'))) ||
        text.includes('restore your chat history')) {
      return 'pin';
    }
    if (text.includes('two-factor') || text.includes('two factor') ||
        text.includes('verification code') || text.includes('enter the code') ||
        text.includes('confirm your identity') || text.includes('security check') ||
        text.includes('remember this browser') || text.includes('verify your identity') ||
        text.includes('código de verificación') || text.includes('verificación en dos pasos') ||
        text.includes('confirmar tu identidad') || text.includes('recordar este navegador')) {
      return 'verify';
    }
  }
  return '';
})()
"""

_JS_THREAD_STATE = r"""
return (() => {
  const composer = document.querySelector('div[contenteditable="true"][role="textbox"]');
  const main = document.querySelector('div[role="main"]');
  let messageCount = 0;
  if (main) {
    messageCount = [...main.querySelectorAll('[role="article"] [role="button"][aria-label]')]
      .filter(b => (b.getAttribute('aria-label') || '').includes('Message sent')).length;
  }
  return JSON.stringify({
    hasComposer: !!composer,
    hasMain: !!main,
    messageCount: messageCount,
  });
})()
"""

_JS_MESSENGER_READY = r"""
return (() => {
  return !!(document.querySelector('[role="tab"]') &&
            (document.querySelector('div[role="row"]') ||
             document.querySelector('a[href*="/messages/t/"]') ||
             document.querySelector('a[href*="/messages/e2ee/t/"]')));
})()
"""


class MessengerAutomation:
    def __init__(
        self,
        *,
        auto_launch: bool = True,
        port: int | None = None,
        profile_dir: Path | None = None,
        geckodriver_path: Path | None = None,
    ) -> None:
        self.auto_launch = auto_launch
        self.port = port or config.MARIONETTE_PORT
        self.profile_dir = profile_dir or config.FIREFOX_PROFILE
        self.geckodriver_path = geckodriver_path or config.GECKODRIVER_PATH
        self.driver: webdriver.Firefox | None = None
        self.inbox_ready = False
        self._last_full_refresh = 0.0
        self._manual_grace_until = 0.0

    # ------------------------------------------------------------------
    # Conexión y navegación
    # ------------------------------------------------------------------

    def connect(self) -> webdriver.Firefox:
        if self.driver is not None:
            try:
                _ = self.driver.window_handles
                return self.driver
            except WebDriverException:
                self.driver = None
                self.inbox_ready = False
        if not port_open(self.port):
            if not self.auto_launch:
                raise AutomationError(
                    "Firefox no está abierto en modo automatización. "
                    "Ejecuta scripts/launch_firefox.bat y vuelve a intentar."
                )
            launch_firefox(self.profile_dir, self.port)
        self.driver = attach_to_firefox(self.port, self.geckodriver_path)
        self.inbox_ready = False
        self._last_full_refresh = 0.0
        try:
            self.driver.maximize_window()
        except WebDriverException:
            pass
        log.info("Conectado a Firefox por Marionette en el puerto %s", self.port)
        return self.driver

    def _check_blockers(self, driver: webdriver.Firefox) -> None:
        try:
            url = (driver.current_url or "").lower()
        except WebDriverException:
            return
        if any(
            marker in url
            for marker in (
                "checkpoint",
                "captcha",
                "two_step",
                "two-step",
                "two_factor",
                "two-factor",
                "2fa",
                "authentication",
            )
        ):
            self._manual_grace_until = max(self._manual_grace_until, time.time() + 45.0)
            raise CheckpointDetected(
                "Facebook pidió una verificación (checkpoint/captcha). "
                "Resuélvela en la ventana de Firefox y el bot continuará."
            )
        if "login" in url:
            self._manual_grace_until = max(self._manual_grace_until, time.time() + 45.0)
            raise NeedsLogin(
                "Inicia sesión en Facebook en la ventana de Firefox de automatización."
            )
        try:
            blocker = driver.execute_script(_JS_BLOCKERS)
        except WebDriverException:
            return
        if blocker == "login":
            self._manual_grace_until = max(self._manual_grace_until, time.time() + 45.0)
            raise NeedsLogin(
                "Inicia sesión en Facebook en la ventana de Firefox de automatización."
            )
        if blocker == "verify":
            self._manual_grace_until = max(self._manual_grace_until, time.time() + 45.0)
            raise CheckpointDetected(
                "Facebook pide una verificación adicional (código, identidad o recordar navegador). "
                "Complétala en la ventana de Firefox y el bot continuará."
            )
        if blocker == "pin":
            self._manual_grace_until = max(self._manual_grace_until, time.time() + 45.0)
            raise ManualActionRequired(
                "Messenger pide tu PIN de cifrado o restaurar el historial. "
                "Escríbelo en la ventana de Firefox y el bot continuará."
            )

    def ensure_messages_app(self) -> webdriver.Firefox:
        driver = self.connect()
        # Si la página actual ya muestra un bloqueo, no recargamos: podríamos
        # borrar lo que el usuario está escribiendo en el login/PIN.
        self._check_blockers(driver)
        current = (driver.current_url or "").lower()
        on_messages = "facebook.com/messages" in current
        if not on_messages and time.time() < self._manual_grace_until:
            raise NeedsLogin(
                "Completa el inicio de sesión o la verificación en la ventana de Firefox."
            )
        if not on_messages:
            driver.get(config.MESSAGES_URL)
            self.inbox_ready = False
            self._last_full_refresh = time.time()
            self._check_blockers(driver)
        self._wait_for_messenger(driver)
        self._ensure_inbox_view(driver)
        self.inbox_ready = True
        return driver

    def _wait_for_messenger(
        self, driver: webdriver.Firefox, timeout: float = 35.0
    ) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._check_blockers(driver)
            try:
                ready = driver.execute_script(_JS_MESSENGER_READY)
            except WebDriverException:
                ready = False
            if ready:
                return
            time.sleep(0.5)
        raise AutomationError(
            "No se cargó la lista de chats de Messenger. Revisa la ventana de Firefox."
        )

    def _ensure_inbox_view(self, driver: webdriver.Firefox) -> None:
        self._ensure_marketplace_folder(driver)
        time.sleep(0.4)

    def _ensure_marketplace_folder(self, driver: webdriver.Firefox) -> None:
        deadline = time.time() + 25.0
        while time.time() < deadline:
            self._check_blockers(driver)
            info = json.loads(driver.execute_script(_JS_VIEW_INFO))
            if info.get("folder"):
                return
            if info.get("main"):
                tabs = info.get("tabs") or []
                all_selected = any(
                    (tab.get("text") or "").strip().lower() in {"all", "todos"}
                    and tab.get("selected")
                    for tab in tabs
                )
                if not all_selected:
                    self._select_tab(driver, ["All", "Todos"])
                    time.sleep(0.8)
                    continue
                if not info.get("folderRow"):
                    driver.execute_script(_JS_SCROLL_SIDEBAR_TOP)
                    time.sleep(0.5)
                    continue
                clicked = json.loads(driver.execute_script(_JS_FIND_MARKETPLACE_FOLDER))
                if clicked.get("found"):
                    time.sleep(1.0)
                    continue
                time.sleep(0.4)
                continue
            time.sleep(0.5)
        raise AutomationError(
            "No se pudo abrir la carpeta Marketplace de Messenger. "
            "Revisa la ventana de Firefox y vuelve a intentarlo."
        )

    def _select_tab(self, driver: webdriver.Firefox, names: list[str]) -> dict[str, Any]:
        return json.loads(driver.execute_script(_JS_SELECT_TAB, names))

    # ------------------------------------------------------------------
    # Lectura de chats
    # ------------------------------------------------------------------

    def list_unread_threads(self) -> list[dict[str, Any]]:
        driver = self.ensure_messages_app()
        raw = json.loads(driver.execute_script(_JS_LIST_THREADS))
        threads: list[dict[str, Any]] = []
        for item in raw:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            if title and _is_system_title(title):
                continue
            threads.append(item)
        return threads

    def discover_unread_threads(self, max_steps: int = 200) -> list[dict[str, Any]]:
        """Recorre la carpeta Marketplace y devuelve todos los chats no leídos.

        La lista de chats de Messenger es virtualizada: para encontrar todos los
        no leídos hay que desplazarla y esperar a que carguen más filas.
        Solo se revisan conversaciones con actividad de los últimos
        ``config.SCAN_MAX_AGE_DAYS`` días; al llegar a una más antigua se detiene.
        """
        driver = self.ensure_messages_app()
        # La vista de carpeta puede tardar en pintar la primera fila.
        for _ in range(20):
            if json.loads(driver.execute_script(_JS_LIST_THREADS)):
                break
            time.sleep(0.5)
        driver.execute_script(_JS_SCROLL_SIDEBAR_TOP)
        time.sleep(1.0)
        found: dict[str, dict[str, Any]] = {}
        cutoff_reached = False

        def collect() -> bool:
            nonlocal cutoff_reached
            raw = json.loads(driver.execute_script(_JS_LIST_THREADS))
            for item in raw:
                if self._outside_scan_window(item):
                    cutoff_reached = True
                    break
                if not item.get("unread"):
                    continue
                title = (item.get("title") or "").strip()
                href = item.get("href") or ""
                if not href or not title or _is_system_title(title):
                    continue
                found.setdefault(href, item)
            return cutoff_reached

        if collect():
            driver.execute_script(_JS_SCROLL_SIDEBAR_TOP)
            return list(found.values())
        last_total = -1
        for _ in range(max_steps):
            self._check_blockers(driver)
            raw_info = driver.execute_script(_JS_SCROLL_SIDEBAR_STEP)
            info = json.loads(raw_info) if raw_info else None
            if not info:
                break
            time.sleep(1.1)
            if collect():
                break
            if info.get("atBottom"):
                # A veces Messenger añade más filas después de llegar al final.
                time.sleep(1.2)
                if collect():
                    break
                raw_again = driver.execute_script(_JS_SCROLL_SIDEBAR_STEP)
                again = json.loads(raw_again) if raw_again else None
                if not again:
                    break
                total = int(again.get("total") or 0)
                if again.get("atBottom") and total == last_total:
                    collect()
                    break
                last_total = total
        else:
            log.warning(
                "La búsqueda de no leídos alcanzó el máximo de %s desplazamientos; "
                "puede haber chats más antiguos sin revisar.",
                max_steps,
            )
        if cutoff_reached:
            log.info(
                "Búsqueda detenida al alcanzar conversaciones de más de %s días.",
                config.SCAN_MAX_AGE_DAYS,
            )
        driver.execute_script(_JS_SCROLL_SIDEBAR_TOP)
        return list(found.values())

    def check_unread_top(self) -> list[dict[str, Any]]:
        """Vistazo rápido a la parte superior de la carpeta Marketplace.

        Sirve para detectar mensajes nuevos sin recorrer toda la lista. Un chat
        con actividad nueva sube al principio de la carpeta.
        """
        driver = self.ensure_messages_app()
        driver.execute_script(_JS_SCROLL_SIDEBAR_TOP)
        time.sleep(0.7)
        raw: list[dict[str, Any]] = []
        for _ in range(5):
            raw = json.loads(driver.execute_script(_JS_LIST_THREADS))
            if raw:
                break
            time.sleep(0.3)
        result: list[dict[str, Any]] = []
        for item in raw:
            if self._outside_scan_window(item):
                break
            if not item.get("unread"):
                continue
            title = (item.get("title") or "").strip()
            if not title or _is_system_title(title):
                continue
            result.append(item)
        return result

    def _outside_scan_window(self, item: dict[str, Any]) -> bool:
        age = parse_age_seconds(item.get("time_text"), item.get("time_aria"))
        if age is None:
            # Si Messenger cambia el formato de fecha, detenerse es preferible
            # a seguir recorriendo la carpeta hasta chats de hace meses.
            log.info(
                "No se pudo interpretar la antigüedad de %s (%s / %s); se detiene el recorrido.",
                item.get("title") or item.get("href"),
                item.get("time_text"),
                item.get("time_aria"),
            )
            return True
        return age > config.SCAN_MAX_AGE_DAYS * 86400

    def read_thread(self, href: str, url: str) -> ThreadSnapshot:
        driver = self.connect()
        driver.get(url)
        self.inbox_ready = False
        self._check_blockers(driver)
        self._wait_for_thread(driver)
        snapshot = None
        for attempt in range(4):
            snapshot = self._extract_thread(driver, href=href)
            if snapshot.raw_message_count > 0 and snapshot.senders_confident:
                self.inbox_ready = False
                return snapshot
            if attempt < 3:
                log.info(
                    "Lectura incompleta de %s (labels=%s, remitentes_ok=%s); reintentando.",
                    href,
                    snapshot.raw_message_count,
                    snapshot.senders_confident,
                )
                time.sleep(0.8)
                self._wait_for_thread(driver)
        self.inbox_ready = False
        raise ThreadLoadError(
            "No se pudo leer la conversación de forma consistente. "
            "Messenger pudo marcarla como leída; revísala manualmente."
        )

    def _wait_for_thread(
        self, driver: webdriver.Firefox, timeout: float = 35.0
    ) -> None:
        deadline = time.time() + timeout
        last_count = -1
        stable_since: float | None = None
        while time.time() < deadline:
            self._check_blockers(driver)
            try:
                state = json.loads(driver.execute_script(_JS_THREAD_STATE))
            except WebDriverException:
                state = {}
            if state.get("hasComposer") and state.get("hasMain"):
                count = int(state.get("messageCount") or 0)
                if count > 0:
                    if count != last_count:
                        last_count = count
                        stable_since = time.time()
                    elif stable_since is not None and time.time() - stable_since >= 0.8:
                        time.sleep(0.25)
                        return
                else:
                    last_count = 0
                    stable_since = None
            time.sleep(0.5)
        raise ThreadLoadError(
            "No se pudo abrir la conversación. Puede que ya no exista o que Messenger haya cambiado."
        )

    def _extract_thread(self, driver: webdriver.Firefox, *, href: str) -> ThreadSnapshot:
        self._check_blockers(driver)
        data = json.loads(driver.execute_script(_JS_EXTRACT_THREAD))
        headings = data.get("headings") or []
        title = _pick_title(headings)
        if not title:
            composer_aria = data.get("composerAria") or ""
            title = re.sub(r"^(Write to |Escribe a )", "", composer_aria).strip()
        contact_name, listing_title = _split_title(title)
        messages: list[dict[str, Any]] = []
        started_chat_seen = False
        raw_labels = data.get("messageLabels") or []
        contact_identity = _identity(contact_name)
        senders_confident = True
        for label in raw_labels:
            match = _MESSAGE_SENT_RE.match(label)
            if not match:
                continue
            raw_sender = match.group(1).strip()
            text = match.group(2).strip()
            outgoing_sender = raw_sender.casefold() in {"you", "tú"}
            sender = raw_sender or contact_name or "Comprador"
            if (
                contact_identity
                and not outgoing_sender
                and _identity(sender) != contact_identity
            ):
                senders_confident = False
            if _is_system_message(text):
                if _is_started_chat_message(text):
                    started_chat_seen = True
                continue
            outgoing = outgoing_sender
            messages.append(
                {
                    "sender": sender,
                    "text": text,
                    "outgoing": outgoing,
                    "label": label,
                }
            )
        last_message = messages[-1] if messages else None
        last_incoming = next(
            (m for m in reversed(messages) if not m.get("outgoing")), None
        )
        fingerprint = (
            _fingerprint(last_incoming) if last_incoming is not None else None
        )
        return ThreadSnapshot(
            href=href,
            title=title,
            contact_name=contact_name,
            listing_title=listing_title,
            messages=messages,
            last_message=last_message,
            last_incoming=last_incoming,
            fingerprint=fingerprint,
            started_chat_seen=started_chat_seen,
            raw_message_count=len(raw_labels),
            senders_confident=senders_confident,
        )

    # ------------------------------------------------------------------
    # Envío (solo tras aprobación humana)
    # ------------------------------------------------------------------

    def send_reply(
        self,
        *,
        href: str,
        url: str,
        text: str,
        media_paths: list[Path],
        expected_contact: str = "",
        expected_listing: str = "",
        expected_thread_id: str = "",
        media_to_text_delay: float = 0.0,
        media_first: bool = True,
        require_last_outgoing: bool = False,
    ) -> None:
        text = (text or "").strip()
        if not text and not media_paths:
            raise SendError("No hay mensaje ni archivos para enviar.")
        for path in media_paths:
            if not path.exists() or not path.is_file():
                raise SendError(f"No se encontró el archivo multimedia: {path.name}")

        driver = self.connect()
        driver.get(url)
        self.inbox_ready = False
        self._check_blockers(driver)
        self._wait_for_thread(driver)
        snapshot = self._extract_thread(driver, href=href)

        if expected_thread_id:
            current_id = _thread_id_from_url(driver.current_url or "")
            if current_id and current_id != expected_thread_id:
                raise SendError(
                    "La conversación abierta no coincide con la del borrador. No se envió nada."
                )
        if expected_contact and _norm_space(snapshot.contact_name) != _norm_space(expected_contact):
            raise SendError(
                "El chat abierto no coincide con el comprador del borrador. No se envió nada."
            )
        if expected_listing and snapshot.listing_title and (
            _norm_space(snapshot.listing_title) != _norm_space(expected_listing)
        ):
            raise SendError(
                "El producto de la conversación cambió. No se envió nada; revisa el borrador."
            )
        if require_last_outgoing and (
            snapshot.raw_message_count <= 0 or not snapshot.senders_confident
        ):
            raise SendError(
                "No se pudo verificar el estado del chat. No se envió el recordatorio.",
                partial=False,
            )
        if require_last_outgoing and (
            snapshot.last_message is None or not snapshot.last_message.get("outgoing")
        ):
            raise ThreadChanged(
                "El comprador respondió mientras se preparaba el mensaje. "
                "No se envió el recordatorio.",
                snapshot,
            )

        sent_anything = False
        media_sent_at: float | None = None
        try:
            if media_first:
                if media_paths:
                    self._send_media(driver, media_paths)
                    sent_anything = True
                    media_sent_at = time.time()
                if text:
                    not_before = None
                    if media_sent_at is not None and media_to_text_delay > 0:
                        not_before = media_sent_at + media_to_text_delay
                    self._send_text(driver, text, send_not_before=not_before)
                    sent_anything = True
            else:
                if text:
                    self._send_text(driver, text)
                    sent_anything = True
                if media_paths:
                    self._send_media(driver, media_paths)
                    sent_anything = True
        except SendError as exc:
            exc.partial = exc.partial or sent_anything
            raise
        except (AutomationError, WebDriverException) as exc:
            raise SendError(
                f"Fallo al enviar: {exc}", partial=sent_anything
            ) from exc
        finally:
            self.inbox_ready = False

    def _send_text(
        self,
        driver: webdriver.Firefox,
        text: str,
        *,
        send_not_before: float | None = None,
    ) -> None:
        composer = self._get_composer(driver)
        self._clear_composer(composer)
        composer = self._get_composer(driver)
        composer.click()
        time.sleep(0.2)
        typed_ok = True
        for char in text:
            try:
                self._type_char(driver, composer, char)
                time.sleep(0.006)
            except (StaleElementReferenceException, WebDriverException):
                # Messenger re-renderiza el compositor; lo recuperamos y seguimos.
                composer = self._get_composer(driver)
                composer.click()
                try:
                    self._type_char(driver, composer, char)
                except WebDriverException:
                    typed_ok = False
                    break
        if not typed_ok:
            raise SendError(
                "No se pudo escribir el mensaje en el compositor. No se envió nada."
            )
        time.sleep(0.5)
        composer = self._get_composer(driver)
        if _norm_space(composer.get_attribute("innerText") or "") != _norm_space(text):
            raise SendError(
                "El texto escrito no coincide con el borrador. No se envió nada; revisa el compositor."
            )
        if send_not_before is not None:
            remaining = send_not_before - time.time()
            if remaining > 0:
                time.sleep(remaining)
        clicked = self._click_send_button(driver)
        if not clicked:
            composer.send_keys(Keys.ENTER)
        if not self._wait_composer_empty(driver, timeout=20.0):
            raise SendError(
                "El mensaje no se confirmó como enviado. Revisa el chat en Messenger.",
                partial=True,
            )

    def _type_char(self, driver: webdriver.Firefox, composer, char: str) -> None:
        if char == "\n":
            ActionChains(driver).key_down(Keys.SHIFT).send_keys(
                Keys.ENTER
            ).key_up(Keys.SHIFT).perform()
        else:
            composer.send_keys(char)

    def _send_media(self, driver: webdriver.Firefox, media_paths: list[Path]) -> None:
        if not media_paths:
            return
        try:
            file_input = self._first_visible_or_present(driver, 'input[type="file"]')
        except NoSuchElementException as exc:
            raise SendError(
                "No se encontró el botón para adjuntar archivos en el chat.", partial=False
            ) from exc
        try:
            file_input.send_keys(*[str(p.resolve()) for p in media_paths])
        except WebDriverException as exc:
            raise SendError(
                f"No se pudieron adjuntar los archivos: {exc}", partial=False
            ) from exc

        self._wait_for_attachments(driver, expected=len(media_paths))
        clicked = self._click_send_button(driver)
        if not clicked:
            composer = self._get_composer(driver)
            composer.send_keys(Keys.ENTER)
        try:
            self._wait_attachments_sent(driver, timeout=150.0)
        except AutomationError as exc:
            raise SendError(
                "Los mensajes con archivos pueden estar enviándose, pero no se pudo confirmar. "
                "Revisa el chat antes de reenviar.",
                partial=True,
            ) from exc

    def _get_composer(self, driver: webdriver.Firefox):
        try:
            composers = driver.find_elements(
                By.CSS_SELECTOR, 'div[contenteditable="true"][role="textbox"]'
            )
        except WebDriverException as exc:
            raise ThreadLoadError("No se pudo localizar el cuadro de mensaje.") from exc
        if not composers:
            raise ThreadLoadError("No se encontró el cuadro de mensaje del chat.")
        preferred = None
        for element in composers:
            aria = element.get_attribute("aria-label") or ""
            if re.match(r"^(Write to |Escribe a )", aria):
                preferred = element
                break
        return preferred or composers[-1]

    def _clear_composer(self, composer) -> None:
        composer.click()
        time.sleep(0.1)
        composer.send_keys(Keys.CONTROL, "a")
        composer.send_keys(Keys.BACKSPACE)
        time.sleep(0.3)

    def _get_send_button(self, driver: webdriver.Firefox):
        buttons = driver.find_elements(
            By.CSS_SELECTOR, 'div[role="button"], button, [role="button"]'
        )
        for button in buttons:
            try:
                label = (button.get_attribute("aria-label") or "").strip().lower()
            except StaleElementReferenceException:
                continue
            if label in _TYPE_SEND_BUTTON_LABELS:
                return button
        return None

    def _click_send_button(
        self, driver: webdriver.Firefox, timeout: float = 90.0
    ) -> bool:
        deadline = time.time() + timeout
        while True:
            button = self._get_send_button(driver)
            if not button:
                return False
            try:
                disabled = (
                    (button.get_attribute("aria-disabled") or "").lower() == "true"
                    or button.get_attribute("disabled") is not None
                )
                if not disabled:
                    self.driver.execute_script(
                        "arguments[0].scrollIntoView({block: 'center'})", button
                    )
                    button.click()
                    return True
            except (ElementClickInterceptedException, StaleElementReferenceException):
                try:
                    driver.execute_script("arguments[0].click()", button)
                    return True
                except WebDriverException:
                    pass
            except WebDriverException:
                pass
            if time.time() >= deadline:
                raise SendError(
                    "El botón de enviar no se habilitó a tiempo. Revisa la ventana de Firefox.",
                    partial=False,
                )
            time.sleep(0.5)

    def _wait_composer_empty(
        self, driver: webdriver.Firefox, timeout: float = 20.0
    ) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                composer = self._get_composer(driver)
                if not (composer.get_attribute("innerText") or "").strip():
                    # El botón de enviar desaparece cuando el mensaje sale.
                    if self._get_send_button(driver) is None:
                        return True
            except (ThreadLoadError, WebDriverException):
                pass
            time.sleep(0.4)
        return False

    def _attachment_buttons(self, driver: webdriver.Firefox) -> list:
        try:
            buttons = driver.find_elements(By.CSS_SELECTOR, '[aria-label^="Remove attachment"]')
            return buttons
        except WebDriverException:
            return []

    def _wait_for_attachments(
        self, driver: webdriver.Firefox, expected: int, timeout: float = 30.0
    ) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(self._attachment_buttons(driver)) >= expected:
                time.sleep(1.0)
                return
            time.sleep(0.4)
        raise SendError(
            "No se pudieron preparar los archivos adjuntos. No se envió nada.",
            partial=False,
        )

    def _wait_attachments_sent(
        self, driver: webdriver.Firefox, timeout: float = 150.0
    ) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self._attachment_buttons(driver):
                try:
                    composer = self._get_composer(driver)
                    if not (composer.get_attribute("innerText") or "").strip():
                        return
                except (ThreadLoadError, WebDriverException):
                    pass
            time.sleep(0.6)
        raise AutomationError("Los adjuntos no se confirmaron como enviados.")

    def _first_visible_or_present(self, driver: webdriver.Firefox, selector: str):
        elements = driver.find_elements(By.CSS_SELECTOR, selector)
        if not elements:
            raise NoSuchElementException(selector)
        return elements[0]


# ---------------------------------------------------------------------------
# Utilidades de parseo
# ---------------------------------------------------------------------------

def _norm_space(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\u202f", " ")).strip()


def _identity(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return _norm_space(text).casefold()


def _is_system_message(text: str) -> bool:
    normalized = _norm_space(text).lower()
    return any(phrase in normalized for phrase in _SYSTEM_MESSAGE_PHRASES)


def _is_started_chat_message(text: str) -> bool:
    normalized = _norm_space(text).lower()
    return any(
        phrase in normalized
        for phrase in ("started this chat", "inició este chat", "inicio este chat")
    )


def parse_age_seconds(time_text: str | None, time_aria: str | None) -> float | None:
    """Convierte las etiquetas relativas de Messenger (1h, 2 días, a day ago…)."""
    for raw in (time_aria, time_text):
        text = _norm_space(raw or "").lower()
        if not text:
            continue
        if any(word in text for word in ("just now", "ahora mismo", "active now")):
            return 0.0
        if text in {"now", "hoy", "today"}:
            return 0.0
        if text in {"yesterday", "ayer"}:
            return 86400.0
        if "last week" in text or "la semana pasada" in text:
            return 7 * 86400.0
        if "last month" in text or "el mes pasado" in text:
            return 30 * 86400.0
        match = _AGE_ARIA_RE.search(text)
        if match:
            token = match.group(1).lower()
            count = 1 if token in {"a", "an", "one"} else int(token)
            return float(count * _AGE_UNITS[match.group(2).lower()])
        match = _AGE_SHORT_RE.search(text)
        if match:
            return float(int(match.group(1)) * _AGE_UNITS[match.group(2).lower()])
    return None


def _pick_title(headings: list[str]) -> str:
    prefixes = (
        "Conversation titled ",
        "Conversación titulada ",
    )
    for heading in headings:
        for prefix in prefixes:
            if heading.startswith(prefix):
                return heading[len(prefix) :].strip()
    prefixes_with = (
        "Conversation with ",
        "Conversación con ",
    )
    for heading in headings:
        for prefix in prefixes_with:
            if heading.startswith(prefix):
                return heading[len(prefix) :].strip()
    for heading in headings:
        if heading in {"Messages", "Compose", "Mensajes", "Redactar"}:
            continue
        if " · " in heading or " • " in heading:
            return heading
    return ""


def _split_title(title: str) -> tuple[str, str]:
    title = _norm_space(title)
    parts = _HAS_TITLE_SPLIT_RE.split(title, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return title, ""


def _is_system_title(title: str) -> bool:
    from . import products

    name = _split_title(title)[0]
    return products.is_system_chat(name)


def _fingerprint(message: dict[str, Any]) -> str:
    raw = "\x1f".join(
        [
            str(message.get("sender") or ""),
            str(message.get("text") or ""),
            str(message.get("label") or ""),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def thread_key_from_href(href: str) -> str:
    path = href
    if "facebook.com" in href:
        from urllib.parse import urlparse

        path = urlparse(href).path
    return path.split("?", 1)[0].rstrip("/") + "/"


def _thread_id_from_url(url: str) -> str:
    match = re.search(r"/t/(\d+)", url or "")
    return match.group(1) if match else ""
