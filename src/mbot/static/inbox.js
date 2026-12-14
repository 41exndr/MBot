(() => {
  "use strict";

  const pendingList = document.getElementById("pending-list");
  const pendingCount = document.getElementById("pending-count");
  const emptyState = document.getElementById("empty-state");
  const offlineBanner = document.getElementById("offline-banner");
  const historyList = document.getElementById("history-list");
  const template = document.getElementById("draft-template");
  const statusPill = document.getElementById("worker-status");
  const statusText = document.getElementById("worker-status-text");
  const scanButton = document.getElementById("scan-button");
  const inactiveBanner = document.getElementById("inactive-banner");
  const notifyButton = document.getElementById("notify-button");

  if (!pendingList || !template || !statusPill) return;

  const OFFLINE_DEFAULT = offlineBanner ? offlineBanner.textContent : "";

  const STATUS_LABELS = {
    pending: "Pendiente",
    queued: "En cola",
    sending: "Enviando",
    sent: "Enviado",
    ignored: "Ignorado",
    superseded: "Reemplazado",
  };

  const WORKER_CLASSES = {
    connected: "status-ok",
    scanning: "status-working",
    sending: "status-working",
    starting: "status-idle",
    connecting: "status-idle",
    inactive: "status-idle",
    standby: "status-idle",
    waiting: "status-working",
    needs_login: "status-warn",
    checkpoint: "status-warn",
    needs_pin: "status-warn",
    error: "status-error",
    disabled: "status-idle",
  };

  const MESSAGE_PLACEHOLDERS = {
    "One rich content attachment attached": "📎 Adjunto",
    "One audio file attached": "🎤 Audio",
    "One photo attached": "🖼 Foto",
    "One video attached": "🎥 Video",
  };

  const state = {
    products: [],
    productsById: new Map(),
    cards: new Map(),
    knownIds: null,
    lastStatus: null,
    scanBusy: false,
    pollBusy: false,
    pollQueued: false,
    historySignature: null,
    productsLoaded: false,
  };

  // ------------------------------------------------------------------
  // Utilidades
  // ------------------------------------------------------------------

  async function fetchJSON(url) {
    const response = await fetch(url, { cache: "no-store" });
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      // La respuesta no era JSON.
    }
    if (!response.ok) {
      const message =
        (data && (data.error || data.message)) ||
        `El servidor local respondió con error ${response.status}.`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data || {};
  }

  async function postJSON(url, body) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      // La respuesta no era JSON.
    }
    if (!response.ok) {
      const message =
        (data && (data.error || data.message)) ||
        `El servidor local respondió con error ${response.status}.`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data || {};
  }

  function createElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = text;
    return element;
  }

  function prettyText(text) {
    const value = (text || "").trim();
    if (!value) return "";
    return MESSAGE_PLACEHOLDERS[value] || value;
  }

  function formatDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    try {
      return date.toLocaleString("es-VE", { dateStyle: "short", timeStyle: "short" });
    } catch (_) {
      return date.toLocaleString();
    }
  }

  function formatNumber(value) {
    if (value === null || value === undefined || value === "") return "";
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value);
    if (Number.isInteger(number)) return String(number);
    return number.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
  }

  function initials(name) {
    const parts = (name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    return parts
      .slice(0, 2)
      .map((part) => part[0])
      .join("")
      .toUpperCase();
  }

  function statusOfWorker(worker) {
    if (!worker) return { label: "Sin estado", className: "status-idle" };
    const base = worker.message || "Esperando…";
    const className = WORKER_CLASSES[worker.state] || "status-idle";
    return { label: base, className };
  }

  function showBanner(message) {
    if (!offlineBanner) return;
    offlineBanner.textContent = message || OFFLINE_DEFAULT;
    offlineBanner.hidden = false;
  }

  function hideBanner() {
    if (!offlineBanner) return;
    offlineBanner.textContent = OFFLINE_DEFAULT;
    offlineBanner.hidden = true;
  }

  // ------------------------------------------------------------------
  // Productos y plantillas (la misma lógica que el servidor)
  // ------------------------------------------------------------------

  function renderTemplate(templateText, product, buyerName) {
    if (!templateText) return "";
    const mapping = {
      titulo: (product && product.title) || "",
      precio_usd: formatNumber(product && product.price_usd),
      precio_bcv_usd: formatNumber(product && product.price_bcv_usd),
      nombre: (buyerName || "").trim(),
    };
    return templateText.replace(/\{(titulo|precio_usd|precio_bcv_usd|nombre)\}/g, (match, key) => {
      return Object.prototype.hasOwnProperty.call(mapping, key) ? mapping[key] : match;
    });
  }

  function suggestedFor(product, buyerName) {
    if (!product) return "";
    if (product.status === "sold") {
      const soldTemplate =
        (product.sold_message || "").trim() ||
        "Hola {nombre}, gracias por tu mensaje. Ese producto ya está vendido.";
      return renderTemplate(soldTemplate, product, buyerName).trim();
    }
    const templateText = (product.preferred_message || "").trim();
    if (!templateText) return "";
    return renderTemplate(templateText, product, buyerName).trim();
  }

  function numericTokens(text) {
    const cleaned = String(text || "").replace(/(\d+)\s*(?:en|in)\s*1\b/gi, "$1");
    const tokens = new Set();
    for (const match of cleaned.matchAll(/\d+/g)) {
      tokens.add(String(Number(match[0])));
    }
    return tokens;
  }

  function numericConflict(listingTitle, product) {
    if (!product) return false;
    const listingNumbers = numericTokens(listingTitle);
    const productNumbers = numericTokens(
      `${product.title || ""} ${product.keywords || ""}`
    );
    if (!listingNumbers.size || !productNumbers.size) return false;
    for (const number of listingNumbers) {
      if (productNumbers.has(number)) return false;
    }
    return true;
  }

  function productById(id) {
    if (id === null || id === undefined || id === "") return null;
    return state.productsById.get(Number(id)) || null;
  }

  function fillProductSelect(select, selectedId) {
    select.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = state.products.length
      ? "— Seleccionar producto —"
      : "Sin productos en el catálogo";
    select.appendChild(placeholder);
    state.products.forEach((product) => {
      const option = document.createElement("option");
      option.value = String(product.id);
      let label = product.title;
      if (product.status === "sold") label += " · Vendido";
      else if (product.status === "reserved") label += " · Reservado";
      option.textContent = label;
      select.appendChild(option);
    });
    select.value = selectedId ? String(selectedId) : "";
    if (selectedId && select.value !== String(selectedId)) {
      select.value = "";
    }
  }

  function mediaDefaults(product) {
    if (!product) return [];
    if (product.status === "sold") return [];
    return (product.media || []).map((item) => Number(item.id));
  }

  function updateMediaSection(card, product, checkedIds) {
    const container = card.querySelector(".draft-media");
    if (!container) return;
    container.replaceChildren();
    const media = (product && product.media) || [];
    if (!media.length) {
      container.hidden = true;
      return;
    }
    container.hidden = false;
    const checked = new Set((checkedIds || []).map((value) => Number(value)));
    media.forEach((item) => {
      const label = document.createElement("label");
      label.className = "media-chip";
      label.title = item.original_name || "";

      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = String(item.id);
      input.checked = checked.has(Number(item.id));

      const name = document.createElement("span");
      name.className = "media-name";
      name.textContent = item.original_name || "archivo";

      if (item.kind === "image") {
        const image = document.createElement("img");
        image.className = "media-thumb";
        image.loading = "lazy";
        image.alt = "";
        image.src = item.url;
        label.append(input, image, name);
      } else {
        const thumb = createElement("div", "media-thumb video-thumb", "▶");
        label.append(input, thumb, name);
      }
      container.appendChild(label);
    });
  }

  function selectedMediaIds(card) {
    return Array.from(
      card.querySelectorAll(".draft-media input[type=checkbox]:checked")
    ).map((input) => Number(input.value));
  }

  function updateProductDisplay(st) {
    const elements = st.elements;
    const product = productById(elements.productSelect.value);
    elements.productStatus.className = "product-status";
    elements.productStatus.textContent = "";
    if (product) {
      elements.productStatus.classList.add("badge", `badge-${product.status}`);
      elements.productStatus.textContent = {
        available: "Disponible",
        reserved: "Reservado",
        sold: "Vendido",
      }[product.status] || product.status;
    } else if (st.draft.product_id) {
      elements.productStatus.classList.add("badge", "badge-sold");
      elements.productStatus.textContent = "Producto no disponible";
    }

    const warnings = [];
    if (product && product.status === "sold") {
      warnings.push(
        "Este producto está marcado como vendido: se sugiere avisar al comprador."
      );
    }
    if (numericConflict(st.draft.listing_title, product)) {
      warnings.push(
        "Los números del título del chat y del producto seleccionado no coinciden. " +
          "Revisa si es la variante correcta antes de enviar."
      );
    }
    elements.warning.textContent = warnings.join(" ");
    elements.warning.hidden = warnings.length === 0;

    if (elements.useTemplateButton) {
      const suggestion = suggestedFor(product, st.draft.buyer_name);
      elements.useTemplateButton.hidden = !suggestion;
      elements.useTemplateButton.textContent =
        product && product.status === "sold" ? "Usar mensaje de vendido" : "Usar mensaje inicial";
    }
  }

  // ------------------------------------------------------------------
  // Tarjetas de borrador
  // ------------------------------------------------------------------

  function buildConversation(card, draft) {
    const log = card.querySelector(".conversation-log");
    const details = card.querySelector(".conversation-details");
    const messages = Array.isArray(draft.messages) ? draft.messages : [];
    log.replaceChildren();

    const incomingMessages = messages.filter((message) => !message.outgoing);
    const lastIncoming = incomingMessages.length
      ? incomingMessages[incomingMessages.length - 1]
      : null;
    const quoteText =
      draft.last_incoming_text || (lastIncoming && lastIncoming.text) || "";
    card.querySelector(".quote-text").textContent =
      prettyText(quoteText) || "El comprador envió un archivo o un mensaje sin texto.";

    if (!messages.length) {
      details.hidden = true;
      return;
    }
    details.hidden = false;
    messages.forEach((message) => {
      const row = document.createElement("div");
      row.className = `log-message${message.outgoing ? " outgoing" : ""}`;
      const sender = message.outgoing
        ? "Tú"
        : message.sender || draft.buyer_name || "Comprador";
      row.appendChild(createElement("span", "log-sender", sender));
      row.appendChild(createElement("div", "log-text", prettyText(message.text) || "…"));
      log.appendChild(row);
    });
  }

  function updateWhatsApp(card, draft) {
    const container = card.querySelector(".draft-whatsapp");
    const link = card.querySelector(".whatsapp-link");
    const number = card.querySelector(".whatsapp-number");
    if (!container || !link) return;
    if (!draft.phone) {
      container.hidden = true;
      link.removeAttribute("href");
      if (number) number.textContent = "";
      return;
    }
    container.hidden = false;
    link.href =
      draft.whatsapp_url || `https://wa.me/${encodeURIComponent(draft.phone)}`;
    if (number) number.textContent = draft.phone_display || draft.phone;
  }

  function createCard(draft) {
    const fragment = template.content.cloneNode(true);
    const card = fragment.querySelector(".draft-card");
    card.dataset.id = String(draft.id);

    const elements = {
      avatar: card.querySelector(".avatar"),
      buyer: card.querySelector(".draft-buyer"),
      listing: card.querySelector(".draft-listing"),
      status: card.querySelector(".draft-status"),
      time: card.querySelector(".draft-time"),
      quote: card.querySelector(".quote-text"),
      conversationLog: card.querySelector(".conversation-log"),
      conversationDetails: card.querySelector(".conversation-details"),
      productSelect: card.querySelector(".product-select"),
      productStatus: card.querySelector(".product-status"),
      media: card.querySelector(".draft-media"),
      reply: card.querySelector(".reply-text"),
      error: card.querySelector(".draft-error"),
      warning: card.querySelector(".draft-warning"),
      sendButton: card.querySelector(".send-button"),
      ignoreButton: card.querySelector(".ignore-button"),
      useTemplateButton: card.querySelector(".use-template-button"),
    };

    elements.buyer.textContent = draft.buyer_name || "Comprador";
    elements.listing.textContent = draft.listing_title || "Sin título de publicación";
    elements.avatar.textContent = initials(draft.buyer_name);
    elements.time.textContent = formatDate(draft.created_at);
    elements.time.title = draft.created_at || "";

    fillProductSelect(elements.productSelect, draft.product_id);
    const product = productById(elements.productSelect.value);
    elements.reply.value = draft.reply_text || "";

    const defaultMedia = new Set(
      Array.isArray(draft.media_ids) ? draft.media_ids.map((value) => Number(value)) : []
    );
    const productMediaIds = (product && product.media ? product.media : []).map((item) =>
      Number(item.id)
    );
    updateMediaSection(
      card,
      product,
      productMediaIds.filter((id) => defaultMedia.has(id))
    );

    buildConversation(card, draft);
    updateWhatsApp(card, draft);

    const st = {
      card,
      elements,
      draft,
      busy: false,
      localError: null,
      selectedProductId: draft.product_id ? Number(draft.product_id) : null,
    };
    state.cards.set(Number(draft.id), st);

    elementEvent(elements.sendButton, "click", () => handleSend(st));
    elementEvent(elements.ignoreButton, "click", () => handleIgnore(st));
    elementEvent(elements.productSelect, "change", () => handleProductChange(st));
    if (elements.useTemplateButton) {
      elementEvent(elements.useTemplateButton, "click", () => handleUseTemplate(st));
    }

    updateProductDisplay(st);
    applyDraftState(st);
    card.classList.add("is-new");
    return card;
  }

  function elementEvent(element, eventName, handler) {
    if (element) element.addEventListener(eventName, handler);
  }

  function applyDraftState(st) {
    const { elements } = st;
    const actualStatus = st.draft.status || "pending";
    const visualStatus = st.busy ? "sending" : actualStatus;
    const locked = st.busy || actualStatus !== "pending";

    elements.status.dataset.status = visualStatus;
    elements.status.textContent = st.busy
      ? "Enviando…"
      : STATUS_LABELS[actualStatus] || actualStatus;

    elements.reply.disabled = locked;
    elements.productSelect.disabled = locked;
    elements.media.querySelectorAll("input[type=checkbox]").forEach((input) => {
      input.disabled = locked;
    });

    elements.sendButton.disabled = locked;
    elements.ignoreButton.disabled = locked;
    if (elements.useTemplateButton) {
      elements.useTemplateButton.disabled = locked;
    }
    if (st.busy) {
      elements.sendButton.textContent = "Enviando…";
    } else if (actualStatus === "pending") {
      elements.sendButton.textContent = "Aprobar y enviar";
    } else if (actualStatus === "queued" || actualStatus === "sending") {
      elements.sendButton.textContent = "Enviando…";
    } else {
      elements.sendButton.textContent = STATUS_LABELS[actualStatus] || "Cerrado";
    }
    elements.ignoreButton.textContent = actualStatus === "pending" ? "Ignorar" : "—";
    st.card.classList.toggle("locked", locked);
    renderCardError(st);
  }

  function renderCardError(st) {
    const { elements } = st;
    const message =
      st.draft.status === "pending" && !st.busy
        ? st.localError || st.draft.error || ""
        : "";
    elements.error.textContent = message;
    elements.error.hidden = !message;
  }

  function handleProductChange(st) {
    if (st.busy || st.draft.status !== "pending") return;
    const select = st.elements.productSelect;
    const newId = select.value ? Number(select.value) : null;
    const product = productById(newId);
    st.selectedProductId = newId;
    st.localError = null;
    // Cambiar de producto no reescribe la respuesta que el vendedor ya escribió.
    // Las imágenes del producto nuevo empiezan sin seleccionar; el botón
    // "Usar mensaje inicial" sí marca las imágenes y escribe el texto configurado.
    updateMediaSection(st.card, product, []);
    updateProductDisplay(st);
    applyDraftState(st);
  }

  function handleUseTemplate(st) {
    if (st.busy || st.draft.status !== "pending") return;
    const product = productById(st.elements.productSelect.value);
    const suggestion = suggestedFor(product, st.draft.buyer_name);
    if (!suggestion) return;
    st.elements.reply.value = suggestion;
    updateMediaSection(
      st.card,
      product,
      product && product.status !== "sold" ? mediaDefaults(product) : []
    );
    st.localError = null;
    applyDraftState(st);
    st.elements.reply.focus();
  }

  async function handleSend(st) {
    if (st.busy || st.draft.status !== "pending") return;
    const text = st.elements.reply.value.trim();
    const mediaIds = selectedMediaIds(st.card);
    if (!text && !mediaIds.length) {
      st.localError = "Escribe un mensaje o selecciona al menos un archivo.";
      applyDraftState(st);
      return;
    }

    st.busy = true;
    st.localError = null;
    applyDraftState(st);
    try {
      const productId = st.elements.productSelect.value
        ? Number(st.elements.productSelect.value)
        : null;
      await postJSON(`/api/drafts/${st.draft.id}/send`, {
        reply_text: st.elements.reply.value,
        media_ids: mediaIds,
        product_id: productId,
      });
      st.busy = false;
      st.draft.status = "queued";
      applyDraftState(st);
      schedulePoll(150);
    } catch (error) {
      st.busy = false;
      st.localError = error && error.message ? error.message : "No se pudo enviar el borrador.";
      applyDraftState(st);
    }
  }

  async function handleIgnore(st) {
    if (st.busy || st.draft.status !== "pending") return;
    st.busy = true;
    st.localError = null;
    applyDraftState(st);
    try {
      await postJSON(`/api/drafts/${st.draft.id}/ignore`, {});
      st.busy = false;
      st.draft.status = "ignored";
      applyDraftState(st);
      schedulePoll(150);
    } catch (error) {
      st.busy = false;
      st.localError = error && error.message ? error.message : "No se pudo ignorar el borrador.";
      applyDraftState(st);
    }
  }

  function removeCard(id) {
    const st = state.cards.get(Number(id));
    if (!st) return;
    st.card.remove();
    state.cards.delete(Number(id));
  }

  function updateEmptyState(pendingTotal) {
    const count =
      typeof pendingTotal === "number" ? pendingTotal : pendingList.children.length;
    if (pendingCount) pendingCount.textContent = String(count);
    if (emptyState) emptyState.hidden = count !== 0;
    document.title = count
      ? `(${count}) Bandeja · MBot`
      : "Bandeja · MBot";
  }

  // ------------------------------------------------------------------
  // Historial
  // ------------------------------------------------------------------

  function renderHistory(recent) {
    if (!historyList) return;
    const items = Array.isArray(recent) ? recent : [];
    const signature = items
      .map((item) =>
        [
          item.id,
          item.status,
          item.updated_at,
          item.sent_at,
          item.error,
          item.buyer_name,
          item.listing_title,
          item.reply_text,
          (item.media_ids || []).join(","),
        ].join("|")
      )
      .join("||");
    if (signature === state.historySignature) return;
    state.historySignature = signature;
    historyList.replaceChildren();

    if (!items.length) {
      historyList.appendChild(
        createElement(
          "div",
          "history-empty",
          "Aún no hay envíos, borradores ignorados ni borradores reemplazados."
        )
      );
      return;
    }

    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "history-item";

      const top = document.createElement("div");
      top.className = "history-top";
      const title = createElement("div", "history-title");
      const buyer = item.buyer_name || "Comprador";
      title.textContent = item.listing_title
        ? `${buyer} · ${item.listing_title}`
        : buyer;
      const badge = createElement(
        "span",
        `badge badge-${item.status || "ignored"}`,
        item.status_label || STATUS_LABELS[item.status] || item.status || ""
      );
      top.append(title, badge);

      const metaParts = [];
      const when = formatDate(item.sent_at || item.updated_at || item.created_at);
      if (when) metaParts.push(when);
      const mediaCount = Array.isArray(item.media_ids) ? item.media_ids.length : 0;
      if (mediaCount) metaParts.push(`${mediaCount} archivo${mediaCount === 1 ? "" : "s"}`);
      const meta = createElement("div", "history-meta", metaParts.join(" · "));

      let replyText = prettyText(item.reply_text || "");
      if (!replyText) replyText = mediaCount ? "Solo archivos" : "Sin mensaje";
      const message = createElement("div", "history-message", replyText);

      row.append(top, meta, message);
      if (item.error) {
        row.appendChild(createElement("div", "history-error", item.error));
      }
      historyList.appendChild(row);
    });
  }

  // ------------------------------------------------------------------
  // Estado del worker y acciones globales
  // ------------------------------------------------------------------

  function updateStatus(worker) {
    state.lastStatus = worker || null;
    const { label, className } = statusOfWorker(worker);
    statusPill.className = `status-pill ${className}`;
    statusPill.title = label;
    if (statusText) statusText.textContent = label;

    if (scanButton) {
      if (!worker || worker.state === "disabled") {
        scanButton.disabled = true;
        scanButton.textContent = "Sin worker";
      } else {
        const scanning = Boolean(worker.active && worker.scanning);
        scanButton.disabled = state.scanBusy;
        scanButton.textContent = scanning ? "Pausar escaneo" : "Escanear";
        scanButton.classList.toggle("btn-secondary", scanning);
        scanButton.classList.toggle("btn-primary", !scanning);
      }
    }
    if (inactiveBanner) {
      inactiveBanner.hidden =
        !worker || worker.state === "disabled" || Boolean(worker.scanning);
    }
  }

  function applyInbox(data) {
    const pending = Array.isArray(data.pending) ? data.pending : [];
    const recent = Array.isArray(data.recent) ? data.recent : [];
    updateStatus(data.status);

    const pendingIds = new Set(pending.map((draft) => Number(draft.id)));
    const known = state.knownIds;

    if (known === null) {
      state.knownIds = pendingIds;
    } else {
      pending
        .filter((draft) => !known.has(Number(draft.id)))
        .forEach((draft) => {
          known.add(Number(draft.id));
          notifyNewDraft(draft);
        });
    }

    // Quitar tarjetas que ya no están pendientes.
    Array.from(state.cards.keys()).forEach((id) => {
      if (!pendingIds.has(id)) removeCard(id);
    });

    // Actualizar o crear tarjetas.
    pending.forEach((draft) => {
      const id = Number(draft.id);
      const existing = state.cards.get(id);
      if (existing) {
        mergeDraft(existing, draft);
        applyDraftState(existing);
      } else {
        const card = createCard(draft);
        pendingList.prepend(card);
      }
    });

    updateEmptyState(pending.length);
    renderHistory(recent);
  }

  function mergeDraft(st, incoming) {
    const localStatus = st.draft.status;
    const remoteStatus = incoming.status;
    if (
      (localStatus === "queued" || localStatus === "sending" || localStatus === "ignored") &&
      remoteStatus === "pending"
    ) {
      // Una respuesta de sondeo anterior pudo llegar después de nuestra acción.
      // No retrocedemos el estado local.
      st.draft = { ...incoming, status: localStatus };
      return;
    }
    st.draft = incoming;
  }

  async function refreshProducts() {
    const data = await fetchJSON("/api/products");
    const products = Array.isArray(data.products) ? data.products : [];
    state.products = products;
    state.productsById = new Map(products.map((product) => [Number(product.id), product]));
    state.productsLoaded = true;
  }

  async function pollOnce() {
    if (state.pollBusy) {
      state.pollQueued = true;
      return;
    }
    state.pollBusy = true;
    try {
      const data = await fetchJSON("/api/inbox");
      hideBanner();
      applyInbox(data);
    } catch (error) {
      showBanner(OFFLINE_DEFAULT);
    } finally {
      state.pollBusy = false;
      if (state.pollQueued) {
        state.pollQueued = false;
        window.setTimeout(pollOnce, 50);
      }
    }
  }

  function schedulePoll(delay = 150) {
    window.setTimeout(pollOnce, delay);
  }

  function notifyNewDraft(draft) {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    try {
      const title = `Nuevo chat de ${draft.buyer_name || "un comprador"}`;
      const bodyParts = [];
      if (draft.listing_title) bodyParts.push(draft.listing_title);
      if (draft.last_incoming_text) bodyParts.push(prettyText(draft.last_incoming_text));
      const notification = new Notification(title, {
        body: bodyParts.join(" · ") || "Tienes un borrador para revisar.",
        tag: `mbot-draft-${draft.id}`,
      });
      notification.onclick = () => {
        window.focus();
        notification.close();
      };
    } catch (_) {
      // Sin notificaciones del navegador; la interfaz sigue funcionando.
    }
  }

  function setupNotifications() {
    if (!notifyButton) return;
    if (!("Notification" in window)) {
      notifyButton.hidden = true;
      return;
    }
    const updateButton = () => {
      if (Notification.permission === "granted") {
        notifyButton.textContent = "Avisos activos";
        notifyButton.disabled = true;
      } else if (Notification.permission === "denied") {
        notifyButton.textContent = "Avisos bloqueados";
        notifyButton.disabled = true;
      } else {
        notifyButton.textContent = "Activar avisos";
        notifyButton.disabled = false;
      }
    };
    notifyButton.addEventListener("click", async () => {
      try {
        const permission = await Notification.requestPermission();
        updateButton();
        if (permission === "granted") {
          new Notification("Avisos de MBot activados", {
            body: "Te avisaré en este navegador cuando llegue un borrador nuevo.",
          });
        }
      } catch (_) {
        updateButton();
      }
    });
    updateButton();
  }

  async function handleScanToggle() {
    const worker = state.lastStatus;
    if (!worker || worker.state === "disabled") return;
    if (state.scanBusy) return;
    state.scanBusy = true;
    if (scanButton) scanButton.disabled = true;
    try {
      const wantEnabled = !(worker.active && worker.scanning);
      const data = await postJSON("/api/worker/scan", { enabled: wantEnabled });
      if (data.status) updateStatus(data.status);
      schedulePoll(100);
    } catch (error) {
      showBanner((error && error.message) || OFFLINE_DEFAULT);
      schedulePoll(1500);
    } finally {
      state.scanBusy = false;
      if (state.lastStatus) updateStatus(state.lastStatus);
      else if (scanButton) scanButton.disabled = false;
    }
  }

  // ------------------------------------------------------------------
  // Arranque
  // ------------------------------------------------------------------

  scanButton && scanButton.addEventListener("click", handleScanToggle);
  setupNotifications();

  (async function init() {
    try {
      await refreshProducts();
    } catch (_) {
      // Seguimos: la bandeja puede funcionar aunque el catálogo no cargue.
      state.productsLoaded = false;
    }
    await pollOnce();
    window.setInterval(pollOnce, 2000);
  })();
})();
