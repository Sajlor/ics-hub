"use strict";
document.getElementById("setup-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const message = document.getElementById("setup-result");
  const save = document.getElementById("setup-save");
  message.hidden = false;
  if (form.elements.password.value !== form.elements.confirm.value) {
    message.textContent = "Passwords do not match.";
    message.className = "notice bad";
    return;
  }
  save.disabled = true;
  try {
    const response = await fetch("/api/auth/password", {
      method: "PUT",
      headers: {"X-ICS-Hub": "1", "Content-Type": "application/json"},
      body: JSON.stringify({password: form.elements.password.value}),
      cache: "no-store"
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Password change failed.");
    form.reset();
    for (const input of form.querySelectorAll("input")) input.disabled = true;
    message.className = "notice good";
    message.textContent = "Password changed. Continue and sign in using admin and your new password.";
    document.getElementById("setup-go").hidden = false;
  } catch (error) {
    message.className = "notice bad";
    message.textContent = error.message;
    save.disabled = false;
  }
});
