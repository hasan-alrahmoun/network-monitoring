"""Minimal login HTML and static same-origin JSON submission; no framework."""
HTML = '''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sign in</title>
<h1>Sign in</h1><form method="post" action="/auth/login" data-csrf="{proof}">
<label>Username <input name="username" autocomplete="username" required></label>
<label>Password <input name="password" type="password" autocomplete="current-password" required></label>
<button type="submit">Sign in</button></form><p role="status" id="status"></p>
<script src="/auth/login.js" defer></script></html>'''
SCRIPT = '''"use strict";
const form = document.querySelector("form");
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("/auth/login", {
      method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": form.dataset.csrf},
      body: JSON.stringify({username: form.elements.username.value, password: form.elements.password.value})
    });
    form.elements.password.value = "";
    if (response.ok) { window.location.assign("/monitoring"); return; }
    document.querySelector("#status").textContent = "Sign in failed. Please try again.";
  } catch (_) {
    document.querySelector("#status").textContent = "Sign in unavailable. Please try again.";
  } finally { button.disabled = false; }
});'''
