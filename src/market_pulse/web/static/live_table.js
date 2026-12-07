// Refresh prices in place so reading the stock table never navigates the tab.
(() => {
  const delay = Number(document.currentScript.dataset.delay) * 1000;
  async function update() {
    try {
      const response = await fetch("/", {cache: "no-store", signal: AbortSignal.timeout(8000)});
      if (!response.ok) throw new Error("Table unavailable");
      const next = new DOMParser().parseFromString(await response.text(), "text/html");
      next.querySelectorAll("script").forEach(node => node.remove());
      const style = next.head.querySelector("style");
      if (style && !document.head.querySelector("style")) document.head.append(style);
      const table = document.querySelector(".table");
      const position = [table?.scrollLeft || 0, table?.scrollTop || 0];
      const href = document.activeElement?.getAttribute("href");
      document.body.replaceChildren(...next.body.childNodes);
      document.querySelector(".table")?.scrollTo(...position);
      if (href) Array.from(document.links).find(link => link.getAttribute("href") === href)?.focus({preventScroll: true});
    } catch {
      if (!document.getElementById("connection-status")) {
        const message = document.createElement("p");
        message.id = "connection-status";
        message.setAttribute("role", "status");
        message.textContent = "Connection interrupted. Showing the last loaded table.";
        document.body.prepend(message);
      }
    } finally {
      setTimeout(update, delay);
    }
  }
  setTimeout(update, delay);
})();
