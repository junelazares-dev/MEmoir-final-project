window.MemoirApi = {
  async request(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    let response;
    try {
      response = await fetch(path, {
        ...options,
        headers,
        credentials: "same-origin",
      });
    } catch (error) {
      if (error instanceof TypeError) {
        throw new Error("Can't reach the MEMOIR server. Start it with `py app.py` and open http://127.0.0.1:5000.");
      }
      throw error;
    }
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      throw new Error(`The MEMOIR API is unavailable at this address (${response.status}). Start it with \`py app.py\` and open http://127.0.0.1:5000.`);
    }

    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || `Request failed (${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return result;
  },
};

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(error => {
      console.error("MEMOIR service worker registration failed:", error);
    });
  });
}
