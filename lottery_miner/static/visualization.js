/**
 * Your visual extension point. Replace this placeholder with a miner sprite,
 * canvas scene, SVG, or another visual. No build step or dependency is needed.
 *
 * update(status) receives the same measured data as GET /api/status once a
 * second. Use status.running / status.hashrate to drive your animation; use
 * status.events and their unique ids for one-time celebrations. Demo solutions
 * are not Bitcoin. Check status.mode and status.chain before showing rewards.
 *
 * Keep visual updates separate from mining. Calling requestAnimationFrame here
 * is fine, but respect prefers-reduced-motion and cancel timers in destroy().
 * Never place private keys, node RPC credentials, or wallet seeds in this file.
 */
export function mountVisualization(container) {
  const placeholder = document.createElement("div");
  placeholder.className = "visual-placeholder";
  placeholder.innerHTML = `<div class="visual-icon" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="m12 3 8 5v8l-8 5-8-5V8zM4 8l8 5 8-5M12 13v8"/><path d="m8 5 8 5"/></svg></div><h3>Your visual goes here</h3><p>A miner, a pixel world, a live experiment.<br>This space is ready for your idea.</p><div class="visual-status"></div>`;
  container.replaceChildren(placeholder);
  const caption = placeholder.querySelector(".visual-status");

  return {
    update(status) {
      // Replace this line with your animation's state update.
      caption.textContent = status.running
        ? `Receiving live mining data · ${status.mode === "demo" ? "demo" : status.chain}`
        : "Connected to your mining engine";
    },
    destroy() {
      // Cancel your animation frames, observers, and event listeners here.
      container.replaceChildren();
    },
  };
}
