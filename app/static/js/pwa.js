/* ZenoStock IMS Progressive Web App registration & install prompt handler */
(function () {
  let deferredInstallPrompt = null;

  function updateInstallButtons(visible) {
    document.querySelectorAll("[data-pwa-install]").forEach((btn) => {
      btn.classList.toggle("hidden", !visible);
    });
  }

  function isStandaloneMode() {
    return (
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true
    );
  }

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferredInstallPrompt = e;
    if (!isStandaloneMode()) {
      updateInstallButtons(true);
    }
  });

  window.addEventListener("appinstalled", function () {
    deferredInstallPrompt = null;
    updateInstallButtons(false);
    if (typeof window.showToast === "function") {
      window.showToast("ZenoStock IMS installed as an app");
    }
  });

  window.promptPwaInstall = async function () {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      const choice = await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      if (choice && choice.outcome === "accepted") {
        updateInstallButtons(false);
      }
      return;
    }
    const msg =
      "To install ZenoStock as an app: click the browser Install icon in the address bar (or Share -> Add to Home Screen on iOS).";
    if (typeof window.showToast === "function") {
      window.showToast(msg, "info");
    } else {
      alert(msg);
    }
  };

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {
        // Registration can fail silently in unsupported private contexts
      });
    });
  }
})();
