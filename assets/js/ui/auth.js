const form = document.getElementById("login-form");
const errEl = document.getElementById("login-error");
const btnLbl = document.getElementById("btn-label");
const btnSpin = document.getElementById("btn-spinner");
const btn = document.getElementById("btn-login");
const quickLoginBtn = document.getElementById("btn-quick-login");
const usernameInput = document.getElementById("inp-username");
const passwordInput = document.getElementById("inp-password");

function setLoadingState(isLoading) {
  btn.disabled = isLoading;
  if (quickLoginBtn) {
    quickLoginBtn.disabled = isLoading;
  }
  btnLbl.classList.toggle("hidden", isLoading);
  btnSpin.classList.toggle("hidden", !isLoading);
}

async function performLogin(username, password) {
  errEl.classList.add("hidden");
  setLoadingState(true);

  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const data = await res.json();

    if (res.ok && data.status === "ok") {
      window.faceDetectionAuth.setToken(data.token);
      if (data.role === "admin" || data.role === "developer") {
        window.location.href = "/dashboard/overview";
      } else {
        window.location.href = "/demo";
      }
      return;
    }

    errEl.textContent = data.message || "帳號或密碼錯誤";
    errEl.classList.remove("hidden");
    setLoadingState(false);
  } catch (err) {
    errEl.textContent = "網路錯誤，請稍後再試";
    errEl.classList.remove("hidden");
    setLoadingState(false);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  await performLogin(usernameInput.value.trim(), passwordInput.value);
});

if (quickLoginBtn) {
  quickLoginBtn.addEventListener("click", async () => {
    usernameInput.value = "developer";
    passwordInput.value = "developer";
    await performLogin("developer", "developer");
  });
}
