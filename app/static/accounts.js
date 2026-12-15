"use strict";
for (const toggle of document.querySelectorAll("button[data-account-toggle]")) {
  const field = document.getElementById(toggle.dataset.accountToggle);
  if (!field) continue;
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    toggle.setAttribute("aria-pressed", String(show));
    toggle.textContent = show ? "Sembunyikan" : "Tampilkan";
  });
}
