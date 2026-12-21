(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("form"), user = $("user"), pass = $("pass"), go = $("go"), err = $("err"), eye = $("eye");
  const next = new URLSearchParams(location.search).get("next") || "/";

  const h = new Date().getHours();
  $("greet").textContent = (h < 5 ? "Up late?" : h < 12 ? "Good morning." : h < 18 ? "Good afternoon." : "Good evening.") + " Sign in to see your money.";

  try { const last = localStorage.getItem("ef_last_user"); if (last) user.value = last; } catch { /* private mode */ }
  (user.value ? pass : user).focus();

  eye.addEventListener("click", () => {
    const show = pass.type === "password";
    pass.type = show ? "text" : "password";
    eye.setAttribute("aria-pressed", String(show));
    eye.setAttribute("aria-label", show ? "Hide password" : "Show password");
    pass.focus();
  });

  function fail(msg) {
    err.textContent = msg; err.hidden = false;
    form.classList.remove("shake"); void form.offsetWidth; form.classList.add("shake");
    go.classList.remove("busy"); go.disabled = false;
    pass.select();
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!user.value.trim()) { user.focus(); return fail("Enter your username."); }
    if (!pass.value) { pass.focus(); return fail("Enter your password."); }
    err.hidden = true; go.classList.add("busy"); go.disabled = true;
    try {
      const r = await fetch("/api/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: user.value.trim(), password: pass.value, remember: $("remember").checked, next }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) return fail(data.error || "Couldn't sign in. Try again.");
      try { localStorage.setItem("ef_last_user", user.value.trim()); } catch { /* fine */ }
      go.classList.remove("busy"); go.classList.add("done"); go.querySelector(".label").textContent = "Welcome ✓";
      form.classList.add("leaving");
      setTimeout(() => location.replace(data.next || "/"), 380);
    } catch {
      fail("Can't reach Easy Finance. Check your connection.");
    }
  });
})();
