// Event admin "Design" tab: theme presets + live preview.
document.addEventListener("DOMContentLoaded", () => {
  const picker = document.querySelector("[data-theme-defaults]");
  if (!picker) return;

  const defaults = JSON.parse(picker.dataset.themeDefaults);
  const fields = ["theme", "color_primary", "color_accent", "color_mode", "font_pair", "hero_layout", "hero_style", "hero_overlay", "button_style"];
  const input = (name) => document.getElementById(`id_${name}`);
  const iframe = document.getElementById("event-live-preview");

  let timer;
  const refreshPreview = () => {
    if (!iframe) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      const url = new URL(iframe.dataset.src);
      for (const name of fields) {
        const value = name === "theme"
          ? picker.querySelector("input:checked")?.value
          : input(name)?.value;
        if (value) url.searchParams.set(name, value);
      }
      iframe.src = url.toString();
    }, 350);
  };

  picker.addEventListener("change", (event) => {
    const preset = defaults[event.target.value];
    if (!preset) return;
    for (const [name, value] of Object.entries(preset)) {
      const el = input(name);
      if (el) {
        el.value = value;
        el.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }
    refreshPreview();
  });

  for (const name of fields.slice(1)) {
    input(name)?.addEventListener("input", refreshPreview);
    input(name)?.addEventListener("change", refreshPreview);
  }
});
