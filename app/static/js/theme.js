(function () {
  "use strict";
  const preferenceKey = "vendor-portal-theme";

  const getPreference = () => {
    try {
      const saved = window.localStorage.getItem(preferenceKey);
      if (saved === "light" || saved === "dark") return saved;
    } catch (e) {
      // Storage can be unavailable in private browsing or restricted contexts.
    }
    return null;
  };

  const preference = getPreference();
  const followsSystem = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  document.documentElement.dataset.theme = preference || (followsSystem && followsSystem.matches ? "dark" : "light");
})();
