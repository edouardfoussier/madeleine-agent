// public/pwa-setup.js — Chainlit front-end polish injected via custom_js.
//
// Two concerns, both invisible to Chainlit's own code :
// 1. Mobile icon / PWA metadata — iOS "Add to home screen" uses our favicon.
// 2. Don't raise the mobile keyboard (or the desktop cursor) after the user
//    clicks a starter pill — it hides the streaming reply and makes the
//    demo GIF look janky.

(function () {
  const head = document.head;
  if (!head) return;

  // ───── 1. Apple / PWA head tags ────────────────────────────────────
  const links = [
    { rel: "apple-touch-icon", href: "/favicon", sizes: "180x180" },
    { rel: "apple-touch-icon", href: "/favicon", sizes: "152x152" },
    { rel: "apple-touch-icon", href: "/favicon", sizes: "120x120" },
    { rel: "icon", href: "/favicon", sizes: "192x192", type: "image/png" },
    { rel: "icon", href: "/favicon", sizes: "512x512", type: "image/png" },
  ];
  const metas = [
    { name: "apple-mobile-web-app-capable", content: "yes" },
    { name: "apple-mobile-web-app-status-bar-style", content: "default" },
    { name: "apple-mobile-web-app-title", content: "Chez Madeleine" },
    { name: "application-name", content: "Chez Madeleine" },
    { name: "theme-color", content: "#faf3e7" }, // cream, matches public/style.css
    { name: "mobile-web-app-capable", content: "yes" },
  ];
  for (const attrs of links) {
    const q = `link[rel="${attrs.rel}"]${attrs.sizes ? `[sizes="${attrs.sizes}"]` : ""}`;
    if (head.querySelector(q)) continue;
    const el = document.createElement("link");
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    head.appendChild(el);
  }
  for (const attrs of metas) {
    if (head.querySelector(`meta[name="${attrs.name}"]`)) continue;
    const el = document.createElement("meta");
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    head.appendChild(el);
  }

  // ───── 2. Suppress the post-starter textarea focus ─────────────────
  //
  // After Chainlit handles a starter click it auto-focuses the composer
  // textarea so the user can keep typing. On mobile this raises the on-
  // screen keyboard and pushes the streaming reply off-screen. On desktop
  // it's harmless but the blinking cursor is distracting in screen-recorded
  // demos. We observe pointer events : if the last tap/click was on a
  // starter-looking button, the next textarea focus is programmatic and
  // we blur it.
  //
  // Heuristic to detect "starter": any <button> that has a visible text
  // label of 2+ chars AND contains no inline SVG icon (Chainlit's composer
  // controls — mic, send, gear — and the feedback thumbs all use Lucide
  // SVGs; starters are plain text with an emoji char).
  let lastTapWasStarter = false;

  document.addEventListener(
    "pointerdown",
    (event) => {
      const btn = event.target instanceof Element ? event.target.closest("button") : null;
      if (!btn) {
        lastTapWasStarter = false;
        return;
      }
      const hasSvgIcon = btn.querySelector("svg") !== null;
      const label = (btn.textContent || "").trim();
      lastTapWasStarter = !hasSvgIcon && label.length >= 2;
    },
    true,
  );

  document.addEventListener("focusin", (event) => {
    if (!(event.target instanceof HTMLTextAreaElement)) return;
    if (lastTapWasStarter) {
      event.target.blur();
      lastTapWasStarter = false;
    }
  });
})();
