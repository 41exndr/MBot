(() => {
  "use strict";

  // Confirmación al eliminar un producto.
  document.querySelectorAll(".js-delete-product").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const title = form.dataset.title || "este producto";
      if (!window.confirm(`¿Eliminar «${title}» y sus archivos? Esta acción no se puede deshacer.`)) {
        event.preventDefault();
      }
    });
  });

  // Insertar variables en el mensaje preferido.
  document.querySelectorAll(".variable-buttons .chip-button").forEach((button) => {
    button.addEventListener("click", () => {
      const field = button.closest(".field");
      const textarea = field ? field.querySelector("textarea") : null;
      if (!textarea) return;
      const variable = button.dataset.variable || "";
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      textarea.value =
        textarea.value.slice(0, start) + variable + textarea.value.slice(end);
      const cursor = start + variable.length;
      textarea.selectionStart = cursor;
      textarea.selectionEnd = cursor;
      textarea.focus();
    });
  });

  // Resumen de archivos elegidos y aviso de tamaño.
  const fileInput = document.getElementById("media");
  const summary = document.getElementById("file-summary");
  if (fileInput && summary) {
    const renderSummary = () => {
      const files = Array.from(fileInput.files || []);
      if (!files.length) {
        summary.textContent = "";
        return;
      }
      const lines = [];
      const big = [];
      files.forEach((file) => {
        const mb = file.size / (1024 * 1024);
        lines.push(`${file.name} (${mb.toFixed(1)} MB)`);
        if (mb > 25) big.push(file.name);
      });
      summary.textContent = `${files.length} archivo(s) seleccionado(s):\n${lines.join("\n")}`;
      if (big.length) {
        const warning = document.createElement("div");
        warning.className = "warn";
        warning.textContent = `⚠ ${big.length} archivo(s) superan ~25 MB; Messenger podría rechazarlos.`;
        summary.appendChild(warning);
      }
    };
    fileInput.addEventListener("change", renderSummary);
  }
})();
