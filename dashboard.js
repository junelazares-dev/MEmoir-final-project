const data = { memories: [], collections: [] };
const LIBRARY_PAGE_SIZE = 5;
const COLLECTION_DESCRIPTIONS = {
  "Little things": "Small moments. Lasting meaning.",
  "Family & belonging": "The people who feel like home.",
  "Places I carry": "Journeys worth returning to.",
  "Growing into me": "Lessons, milestones and new starts.",
  "Food & traditions": "Recipes with a story to tell.",
  "Letters to tomorrow": "A few hopes for what comes next.",
};
const collectionDialog = document.getElementById("collection-dialog");
const appStatus = document.getElementById("app-status");
let profile = { name: "", email: "", aiTermsAccepted: false };
let collectionFilter = "";
let visibleMemoryCount = LIBRARY_PAGE_SIZE;
let newestFirst = true;
let selectedMemoryId = null;
let activeAiMemoryId = null;
let activeAiCollection = null;
let pendingAiRequest = null;
let salutation = "";
let legacyPolicy = { askers: [], memories: [] };
let selectedLegacyAskerId = null;

function showError(error) {
  if (error.status === 401) {
    window.location.replace("signin.html");
    return;
  }
  appStatus.textContent = error.message;
}

function displayDate(value) {
  return new Date(value + "T12:00:00").toLocaleDateString(undefined, {
    day: "2-digit",
    month: "short",
    year: "numeric",
  }).toUpperCase();
}

function setView(name) {
  const appShell = document.querySelector(".app");
  appShell.classList.toggle("memory-detail-mode", name === "memory-detail");
  appShell.classList.toggle("memoir-ai-mode", name === "ai");
  const activeNavigation = name === "memory-detail" ? "ai" :
    name === "legacy" ? "settings" : name;
  document.querySelectorAll(".view").forEach(view =>
    view.classList.toggle("active", view.id === "view-" + name)
  );
  document.querySelectorAll("[data-view]").forEach(button => {
    const active = button.dataset.view === activeNavigation;
    button.classList.toggle("on", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  document.getElementById("current-section").textContent =
    ({
      dashboard: "Dashboard",
      library: "Memory library",
      shared: "Shared with me",
      collections: "Collections",
      legacy: "Legacy Access Policy",
      ai: "Memoir AI",
      "memory-detail": "Memoir AI · Q&A",
      settings: "Settings",
    })[name];
  if (name === "settings") {
    loadProfileForm();
    loadSettingsAwareness();
  }
  if (name === "ai") renderMemoirAI();
    if (name === "legacy") loadLegacyPolicy();
    if (name === "shared") loadSharedMemories();
}

function selectedLegacyAsker() {
    return legacyPolicy.askers.find(asker => asker.id === selectedLegacyAskerId) || null;
}

function renderLegacyPolicy() {
    const askerRoot = document.getElementById("legacy-asker-list");
    askerRoot.replaceChildren();
    if (!legacyPolicy.askers.length) {
      const empty = document.createElement("p");
      empty.className = "legacy-empty";
      empty.textContent = "No askers yet. Add the email address of another registered MEMOIR user.";
      askerRoot.append(empty);
    }
    legacyPolicy.askers.forEach(asker => {
      const row = document.createElement("div");
      row.className = "legacy-asker-row";
      const identity = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = asker.name;
      const email = document.createElement("small");
      email.textContent = asker.email;
      identity.append(name, email);
      const status = document.createElement("span");
      status.className = "legacy-asker-status";
      status.textContent = asker.releaseEnabled
        ? "Scheduled · " + asker.releaseDate
        : "Immediate access";
      const manage = document.createElement("button");
      manage.className = "btn";
      manage.type = "button";
      manage.textContent = asker.id === selectedLegacyAskerId ? "Selected" : "Manage access";
      manage.setAttribute("aria-pressed", String(asker.id === selectedLegacyAskerId));
      manage.addEventListener("click", () => {
        selectedLegacyAskerId = asker.id;
        renderLegacyPolicy();
      });
      const revoke = document.createElement("button");
      revoke.className = "btn legacy-revoke";
      revoke.type = "button";
      revoke.textContent = "Revoke";
      revoke.addEventListener("click", () => revokeLegacyAsker(asker));
      row.append(identity, status, manage, revoke);
      askerRoot.append(row);
    });

    const asker = selectedLegacyAsker();
    const memoryRoot = document.getElementById("legacy-memory-list");
    memoryRoot.replaceChildren();
    document.getElementById("legacy-memory-subtitle").textContent = asker
      ? "Choose which memories " + asker.name + " may view."
      : "Select an asker to manage entry permissions.";
    if (asker && !legacyPolicy.memories.length) {
      const empty = document.createElement("p");
      empty.className = "legacy-empty";
      empty.textContent = "You have no memories yet. New entries remain private until you choose to share them.";
      memoryRoot.append(empty);
    } else if (asker) {
      legacyPolicy.memories.forEach(memory => {
        const label = document.createElement("label");
        label.className = "legacy-memory-choice";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = memory.id;
        checkbox.checked = asker.memoryIds.includes(memory.id);
        checkbox.addEventListener("change", saveLegacyMemoryAccess);
        const details = document.createElement("span");
        const title = document.createElement("strong");
        title.textContent = memory.title;
        const date = document.createElement("small");
        date.textContent = displayDate(memory.date);
        details.append(title, date);
        label.append(checkbox, details);
        memoryRoot.append(label);
      });
    }
    document.getElementById("legacy-release-enabled").checked =
      Boolean(asker && asker.releaseEnabled);
    document.getElementById("legacy-release-date").value =
      asker && asker.releaseDate ? asker.releaseDate : "";
    document.getElementById("legacy-release-enabled").disabled = !asker;
    document.getElementById("legacy-release-date").disabled = !asker;
    document.getElementById("save-legacy-schedule").disabled = !asker;
    document.getElementById("legacy-access-status").textContent = "";
    document.getElementById("legacy-schedule-status").textContent = "";
}

async function loadLegacyPolicy(preferredAskerId = null) {
    try {
      legacyPolicy = await MemoirApi.request("/api/legacy/policy");
      if (preferredAskerId && legacyPolicy.askers.some(asker => asker.id === preferredAskerId)) {
        selectedLegacyAskerId = preferredAskerId;
      } else if (!legacyPolicy.askers.some(asker => asker.id === selectedLegacyAskerId)) {
        selectedLegacyAskerId = legacyPolicy.askers.length ? legacyPolicy.askers[0].id : null;
      }
      renderLegacyPolicy();
    } catch (error) {
      showError(error);
    }
}

async function saveLegacyMemoryAccess() {
    const asker = selectedLegacyAsker();
    if (!asker) return;
    const memoryIds = [...document.querySelectorAll("#legacy-memory-list input:checked")]
      .map(input => input.value);
    try {
      const result = await MemoirApi.request(
        "/api/legacy/askers/" + asker.id + "/access",
        { method: "PUT", body: JSON.stringify({ memoryIds }) }
      );
      asker.memoryIds = result.memoryIds;
      document.getElementById("legacy-access-status").textContent = "Memory permissions saved.";
    } catch (error) {
      document.getElementById("legacy-access-status").textContent = error.message;
      if (error.status === 401) showError(error);
    }
}

async function saveLegacySchedule() {
    const asker = selectedLegacyAsker();
    if (!asker) return;
    const enabled = document.getElementById("legacy-release-enabled").checked;
    const releaseDate = document.getElementById("legacy-release-date").value || null;
    const status = document.getElementById("legacy-schedule-status");
    if (enabled && !releaseDate) {
      status.textContent = "Choose a release date before enabling scheduled release.";
      return;
    }
    try {
      const result = await MemoirApi.request(
        "/api/legacy/askers/" + asker.id + "/schedule",
        { method: "PUT", body: JSON.stringify({ enabled, releaseDate }) }
      );
      asker.releaseEnabled = result.releaseEnabled;
      asker.releaseDate = result.releaseDate;
      renderLegacyPolicy();
      status.textContent = "Release schedule saved.";
    } catch (error) {
      status.textContent = error.message;
      if (error.status === 401) showError(error);
    }
}

async function revokeLegacyAsker(asker) {
    if (!window.confirm("Revoke " + asker.name + "'s access and remove all shared memory permissions?")) return;
    try {
      await MemoirApi.request("/api/legacy/askers/" + asker.id, { method: "DELETE" });
      if (selectedLegacyAskerId === asker.id) selectedLegacyAskerId = null;
      await loadLegacyPolicy();
    } catch (error) {
      showError(error);
    }
}

async function loadSharedMemories() {
    const root = document.getElementById("shared-memory-list");
    root.replaceChildren();
    try {
      const result = await MemoirApi.request("/api/legacy/shared");
      if (!result.memories.length) {
        const empty = document.createElement("p");
        empty.className = "box legacy-empty";
        empty.textContent = "No memories have been shared with you yet.";
        root.append(empty);
        return;
      }
      result.memories.forEach(memory => {
        const article = document.createElement("article");
        article.className = "box shared-memory";
        const meta = document.createElement("small");
        meta.textContent = "SHARED BY " + memory.ownerName.toUpperCase() + " · " + displayDate(memory.date);
        const title = document.createElement("h2");
        title.textContent = memory.title;
        const content = document.createElement("p");
        content.textContent = memory.text;
        article.append(meta, title, content);
        root.append(article);
      });
    } catch (error) {
      showError(error);
    }
}

function cardFor(memory, libraryCard = false) {
  const card = document.createElement("article");
  card.className = "box mem" + (libraryCard ? " library-card" : "");
  card.tabIndex = 0;
  card.setAttribute("role", "button");
  card.setAttribute("aria-label", "View memory: " + memory.title);
  const meta = document.createElement("small");
  meta.textContent = displayDate(memory.date) + " · " +
    Math.max(1, Math.ceil(memory.text.trim().split(/\s+/).length / 220)) + " MIN READ";
  const title = document.createElement("h3");
  title.textContent = memory.title;
  const text = document.createElement("p");
  text.textContent = memory.text.length > 125 ? memory.text.slice(0, 122) + "…" : memory.text;
  card.append(meta, title, text);
  if (memory.collection) {
    const chip = document.createElement("span");
    chip.className = libraryCard ? "chip library-chip" : "chip";
    chip.textContent = memory.collection;
    card.append(chip);
  }
  card.addEventListener("click", () => showMemoryDetail(memory.id));
  card.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      showMemoryDetail(memory.id);
    }
  });
  return card;
}

function showMemoryDetail(memoryId) {
  const memory = data.memories.find(item => item.id === memoryId);
  if (!memory) return;
  selectedMemoryId = memoryId;
  document.getElementById("memory-detail-meta").textContent =
    displayDate(memory.date) + (memory.aiAllowed ? " · SHARED WITH MEMOIR AI" : " · PRIVATE ENTRY");
  document.getElementById("memory-detail-title").textContent = memory.title;

  const tags = document.getElementById("memory-detail-tags");
  tags.replaceChildren();
  [...new Set([...(memory.tags || []), memory.collection].filter(Boolean))].forEach(name => {
    const tag = document.createElement("span");
    tag.className = "memory-detail-tag";
    tag.textContent = name;
    tags.append(tag);
  });

  const body = document.getElementById("memory-detail-body");
  body.replaceChildren();
  memory.text.split(/\n{2,}/).filter(Boolean).forEach(paragraph => {
    const element = document.createElement("p");
    element.textContent = paragraph;
    body.append(element);
  });
  const wordCount = memory.text.trim().split(/\s+/).length;
  document.getElementById("memory-detail-footer").textContent = [
    memory.collection,
    wordCount + " words",
    Math.max(1, Math.ceil(wordCount / 220)) + " min read",
  ].filter(Boolean).join(" / ");

  const canAsk = memory.aiAllowed;
  document.getElementById("memory-ai-note").textContent = canAsk
    ? "Ask about this memory with Memoir AI."
    : "This memory is private. Edit it and allow Memoir AI access before asking about it.";
  document.getElementById("memory-ai-access").textContent = canAsk
    ? "Shared with Memoir AI by you."
    : "Only you can access this memory.";
  document.getElementById("ask-selected-memory").hidden = !canAsk;
  document.getElementById("memory-ai-answer").hidden = true;
  document.getElementById("memory-ai-answer").textContent = "";
  setView("memory-detail");
}

function renderLibraryFilters() {
  const root = document.getElementById("memory-filter-chips");
  root.replaceChildren();
  const filters = [{ name: "All memories", collection: "" }]
    .concat(data.collections.map(name => ({ name, collection: name })));
  filters.forEach(filter => {
    const button = document.createElement("button");
    button.className = "filter-chip";
    button.type = "button";
    button.textContent = filter.name;
    button.setAttribute("aria-pressed", String(collectionFilter === filter.collection));
    button.addEventListener("click", () => {
      collectionFilter = filter.collection;
      visibleMemoryCount = LIBRARY_PAGE_SIZE;
      renderLibrary();
    });
    root.append(button);
  });
}

function renderLibrary() {
  const query = document.getElementById("memory-search").value.trim().toLowerCase();
  const sorted = [...data.memories].sort((a, b) => {
    const order = a.date.localeCompare(b.date);
    return newestFirst ? -order : order;
  });
  const filtered = sorted.filter(memory =>
    (!collectionFilter || memory.collection === collectionFilter) &&
    (!query || [memory.title, memory.text, memory.collection, ...(memory.tags || [])].join(" ").toLowerCase().includes(query))
  );
  const root = document.getElementById("all-memories");
  root.replaceChildren();
  filtered.slice(0, visibleMemoryCount).forEach(memory => root.append(cardFor(memory, true)));
  if (!filtered.length) {
    const empty = document.createElement("p");
    empty.className = "box empty";
    empty.textContent = query ? "No memories match your search." :
      collectionFilter ? "This collection has no memories yet." :
        "No memories yet. Start with a moment you want to keep.";
    root.append(empty);
  }

  const shown = Math.min(visibleMemoryCount, filtered.length);
  const count = data.memories.length;
  document.getElementById("library-count").textContent =
    count + (count === 1 ? " moment, kept close." : " moments, kept close.");
  document.getElementById("library-showing").textContent =
    "Showing " + shown + " of " + filtered.length + " memories";
  document.getElementById("load-more-memories").hidden = shown >= filtered.length;
  renderLibraryFilters();
}

function renderMemories() {
  const sorted = [...data.memories].sort((a, b) => b.date.localeCompare(a.date));
  const recent = document.getElementById("recent-memories");
  recent.replaceChildren();
  sorted.slice(0, 2).forEach(memory => recent.append(cardFor(memory)));
  if (!sorted.length) {
    const empty = document.createElement("p");
    empty.className = "box empty";
    empty.textContent = "Your first memory is waiting to be written.";
    recent.append(empty);
  }

  renderLibrary();
  document.getElementById("memory-count").textContent = data.memories.length;
  document.getElementById("collection-count").textContent = data.collections.length;
  document.getElementById("reflection-count").textContent =
    new Set(data.memories.map(memory => memory.date)).size;
  renderCollections();
}

function renderMemoirAI() {
  const sharedMemories = data.memories.filter(memory => memory.aiAllowed);
  let scopedMemories = sharedMemories;
  if (activeAiMemoryId) {
    scopedMemories = sharedMemories.filter(memory => memory.id === activeAiMemoryId);
  } else if (activeAiCollection) {
    scopedMemories = sharedMemories.filter(memory => memory.collection === activeAiCollection);
  }
  const sourceMemories = scopedMemories.slice(0, 3);
  document.getElementById("ai-welcome-name").textContent =
    profile.name.trim().split(/\s+/)[0] || "there";
  document.getElementById("ai-source-count").textContent =
    "MEMOIR AI · " + sourceMemories.length + " DIARY SOURCE" + (sourceMemories.length === 1 ? "" : "S");
  document.getElementById("ai-welcome-intro").textContent = activeAiMemoryId
    ? "Let’s explore the memory you selected. Your other entries will not be included."
    : activeAiCollection
      ? "Exploring memories in your " + activeAiCollection + " collection."
      : "Your recent entries are ready to explore. Ask about a theme, a moment, or something you’ve been writing about.";

  const sourceRoot = document.getElementById("ai-sources");
  sourceRoot.replaceChildren();
  if (!sourceMemories.length) {
    const empty = document.createElement("p");
    empty.className = "memoir-ai-empty";
    empty.textContent = activeAiMemoryId
      ? "This memory is not shared with Memoir AI."
      : "No shared memories here yet. Edit a memory and allow Memoir AI access to explore it.";
    sourceRoot.append(empty);
  }
  sourceMemories.forEach(memory => {
    const source = document.createElement("button");
    source.className = "memoir-ai-source";
    source.type = "button";
    const title = document.createElement("strong");
    title.textContent = memory.title;
    const meta = document.createElement("small");
    meta.textContent = displayDate(memory.date) + " · View entry ↗";
    source.append(title, meta);
    source.addEventListener("click", () => showMemoryDetail(memory.id));
    sourceRoot.append(source);
  });

  const collectionRoot = document.getElementById("ai-collections");
  collectionRoot.replaceChildren();
  if (!data.collections.length) {
    const empty = document.createElement("span");
    empty.className = "memoir-ai-empty";
    empty.textContent = "Your collections will appear here.";
    collectionRoot.append(empty);
  }
  data.collections.forEach(collection => {
    const button = document.createElement("button");
    button.className = "memoir-ai-collection";
    button.type = "button";
    button.textContent = collection;
    button.setAttribute("aria-pressed", String(activeAiCollection === collection));
    button.addEventListener("click", () => {
      activeAiMemoryId = null;
      activeAiCollection = collection;
      document.getElementById("ai-thread").replaceChildren();
      renderMemoirAI();
      askAiQuestion(
        "What moments or themes appear in my " + collection + " collection?",
        null,
        collection
      );
    });
    collectionRoot.append(button);
  });
}

function renderCollections() {
  const root = document.getElementById("collection-list");
  root.replaceChildren();
  const total = data.collections.length;
  document.getElementById("collection-subtitle").textContent =
    total + " collection" + (total === 1 ? "" : "s") + ", each a little world of its own.";
  if (!data.collections.length) {
    const empty = document.createElement("p");
    empty.className = "box empty";
    empty.textContent = "Collections help you gather memories around the things that matter.";
    root.append(empty);
    return;
  }
  data.collections.forEach(name => {
    const button = document.createElement("button");
    button.className = "box collection-card";
    button.type = "button";
    button.setAttribute("aria-label", "Open collection: " + name);
    const cover = document.createElement("span");
    cover.className = "collection-cover";
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("class", "bf");
    icon.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#butterfly");
    icon.append(use);
    cover.append(icon);
    const heading = document.createElement("h3");
    heading.textContent = name;
    const count = document.createElement("p");
    count.className = "collection-count";
    const number = data.memories.filter(memory => memory.collection === name).length;
    count.textContent = number + " " + (number === 1 ? "memory" : "memories");
    const description = document.createElement("p");
    description.className = "collection-description";
    description.textContent = COLLECTION_DESCRIPTIONS[name] || "Memories that belong together.";
    button.append(cover, heading, count, description);
    button.addEventListener("click", () => {
      collectionFilter = name;
      visibleMemoryCount = LIBRARY_PAGE_SIZE;
      document.getElementById("memory-search").value = "";
      setView("library");
      renderLibrary();
    });
    root.append(button);
  });
}

function openMemory(id) {
  window.location.href = "editor.html" + (id ? "?id=" + encodeURIComponent(id) : "");
}

function loadProfileForm() {
  document.getElementById("profile-name").value = profile.name;
  document.getElementById("profile-email").value = profile.email;
}

async function loadSettingsAwareness() {
  document.getElementById("ai-ack-status").textContent =
    profile.aiTermsAccepted ? "Limitations acknowledged" : "Acknowledgement not yet accepted";
  document.getElementById("ai-enabled-count").textContent =
    data.memories.filter(memory => memory.aiAllowed).length;
  const summary = document.getElementById("privacy-awareness-summary");
  summary.textContent = "Checking your Legacy Access settings…";
  try {
    const policy = await MemoirApi.request("/api/legacy/policy");
    const askers = policy.askers;
    const shareCount = askers.reduce((count, asker) => count + asker.memoryIds.length, 0);
    const scheduledCount = askers.filter(asker => asker.releaseEnabled).length;
    document.getElementById("legacy-grant-count").textContent = shareCount;
    document.getElementById("legacy-asker-count").textContent = askers.length;
    document.getElementById("legacy-schedule-count").textContent = scheduledCount;
    summary.textContent = askers.length
      ? shareCount + " authorized memory share" + (shareCount === 1 ? "" : "s") +
        " across " + askers.length + " registered asker" + (askers.length === 1 ? "" : "s") +
        ". This is separate from Memoir AI access."
      : "No registered askers or Legacy Access shares. Private entries stay private until you choose to share them.";
  } catch (error) {
    summary.textContent = "Sharing details are unavailable: " + error.message;
    if (error.status === 401) showError(error);
  }
}

function openMemoirAI(memoryId = null) {
  activeAiMemoryId = memoryId;
  activeAiCollection = null;
  document.getElementById("ai-thread").replaceChildren();
  setView("ai");
}

function navigateToMemoirAI() {
  if (!profile.aiTermsAccepted) {
    openAiTerms(() => openMemoirAI());
    return;
  }
  openMemoirAI();
}

async function askAiQuestion(question, memoryId = activeAiMemoryId, collection = activeAiCollection) {
  if (!profile.aiTermsAccepted) {
    openAiTerms(() => askAiQuestion(question, memoryId, collection));
    return;
  }
  const thread = document.getElementById("ai-thread");
  const message = document.createElement("article");
  message.className = "memoir-ai-message";
  const userQuestion = document.createElement("p");
  userQuestion.className = "memoir-ai-message-question";
  userQuestion.textContent = question;
  const answer = document.createElement("p");
  answer.className = "memoir-ai-message-answer";
  answer.textContent = "Thinking…";
  message.append(userQuestion, answer);
  thread.append(message);
  const submitButton = document.getElementById("ai-submit");
  submitButton.disabled = true;
  try {
    const body = { prompt: question };
    if (memoryId) body.memoryId = memoryId;
    if (collection) body.collection = collection;
    const result = await MemoirApi.request("/api/ai/reflection", {
      method: "POST",
      body: JSON.stringify(body),
    });
    answer.textContent = result.answer;
    if (result.sources.length) {
      const sourceList = document.createElement("p");
      sourceList.className = "memoir-ai-message-sources";
      sourceList.textContent = "Based on: " +
        result.sources.map(source => source.title + " · " + displayDate(source.date)).join(", ");
      message.append(sourceList);
    }
  } catch (error) {
    answer.textContent = error.message;
    if (error.status === 401) window.location.replace("signin.html");
  } finally {
    submitButton.disabled = false;
  }
}

function openAiTerms(action) {
  pendingAiRequest = action;
  const overlay = document.getElementById("ai-terms-overlay");
  overlay.hidden = false;
  document.querySelector(".app").inert = true;
  document.getElementById("ai-terms-check").checked = false;
  document.getElementById("ai-terms-continue").disabled = true;
  document.getElementById("ai-terms-status").textContent = "";
  document.getElementById("ai-terms-check").focus();
}

function closeAiTerms() {
  document.getElementById("ai-terms-overlay").hidden = true;
  document.querySelector(".app").inert = false;
  document.getElementById("ai-terms-check").checked = false;
  document.getElementById("ai-terms-continue").disabled = true;
  document.getElementById("ai-terms-status").textContent = "";
  pendingAiRequest = null;
}

async function acceptAiTerms() {
  const continueButton = document.getElementById("ai-terms-continue");
  const status = document.getElementById("ai-terms-status");
  if (!document.getElementById("ai-terms-check").checked) return;
  continueButton.disabled = true;
  status.textContent = "Saving your confirmation…";
  try {
    await MemoirApi.request("/api/ai/terms-consent", {
      method: "POST",
      body: JSON.stringify({ accepted: true }),
    });
    profile.aiTermsAccepted = true;
    const action = pendingAiRequest;
    closeAiTerms();
    if (action) action();
  } catch (error) {
    status.textContent = error.message;
    continueButton.disabled = false;
  }
}

async function signOutFromAiTerms() {
  try {
    await MemoirApi.request("/api/signout", { method: "POST" });
    window.location.href = "signin.html";
  } catch (error) {
    document.getElementById("ai-terms-status").textContent = error.message;
  }
}

async function deleteSelectedMemory() {
  if (!selectedMemoryId || !window.confirm("Delete this memory? This cannot be undone.")) return;
  try {
    await MemoirApi.request("/api/memories/" + encodeURIComponent(selectedMemoryId), {
      method: "DELETE",
    });
    data.memories = data.memories.filter(memory => memory.id !== selectedMemoryId);
    selectedMemoryId = null;
    visibleMemoryCount = LIBRARY_PAGE_SIZE;
    renderMemories();
    setView("library");
    appStatus.textContent = "Memory deleted.";
  } catch (error) {
    showError(error);
  }
}

async function initialize() {
  try {
    const state = await MemoirApi.request("/api/state");
    profile = state.user;
    data.memories = state.memories;
    data.collections = state.collections;

    const today = new Date();
    document.getElementById("today").textContent = today.toLocaleDateString(undefined, {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    }).toUpperCase();
    const hour = today.getHours();
    salutation = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
    const firstName = profile.name.trim().split(/\s+/)[0] || "there";
    document.getElementById("greeting").textContent = salutation + ", " + firstName + ".";
    document.getElementById("sidebar-name").textContent = profile.name || "Your journal";
    document.getElementById("sidebar-email").textContent = profile.email;
    loadProfileForm();
    renderMemories();

    const initialView = new URLSearchParams(window.location.search).get("view");
    if (initialView === "ai") {
      navigateToMemoirAI();
    } else if (initialView && ["dashboard", "library", "shared", "collections", "settings", "legacy"].includes(initialView)) {
      setView(initialView);
    }
  } catch (error) {
    showError(error);
  }
}

document.querySelectorAll("[data-view]").forEach(button =>
  button.addEventListener("click", () => {
    if (button.dataset.view === "ai") navigateToMemoirAI();
    else setView(button.dataset.view);
  })
);
document.querySelectorAll("[data-go]").forEach(button =>
  button.addEventListener("click", () => {
    if (button.dataset.go === "ai") navigateToMemoirAI();
    else setView(button.dataset.go);
  })
);
document.querySelectorAll("[data-new-memory]").forEach(button =>
  button.addEventListener("click", () => openMemory())
);
document.getElementById("new-memory").addEventListener("click", () => openMemory());
document.getElementById("memory-search").addEventListener("input", () => {
  visibleMemoryCount = LIBRARY_PAGE_SIZE;
  renderLibrary();
});
document.getElementById("toggle-memory-filters").addEventListener("click", event => {
  const button = event.currentTarget;
  const expanded = button.getAttribute("aria-expanded") === "true";
  button.setAttribute("aria-expanded", String(!expanded));
  document.getElementById("memory-filter-chips").hidden = expanded;
});
document.getElementById("memory-sort").addEventListener("click", event => {
  newestFirst = !newestFirst;
  event.currentTarget.textContent = newestFirst ? "Newest first ↓" : "Oldest first ↑";
  event.currentTarget.setAttribute("aria-label", "Sort memories " + (newestFirst ? "newest" : "oldest") + " first");
  visibleMemoryCount = LIBRARY_PAGE_SIZE;
  renderLibrary();
});
document.getElementById("load-more-memories").addEventListener("click", () => {
  visibleMemoryCount += LIBRARY_PAGE_SIZE;
  renderLibrary();
});
document.getElementById("back-to-library").addEventListener("click", () => setView("library"));
document.getElementById("edit-selected-memory").addEventListener("click", () => {
  if (selectedMemoryId) openMemory(selectedMemoryId);
});
document.getElementById("delete-selected-memory").addEventListener("click", deleteSelectedMemory);
document.getElementById("ask-selected-memory").addEventListener("click", () => {
  if (!selectedMemoryId) return;
  const memoryId = selectedMemoryId;
  openMemoirAI(memoryId);
  askAiQuestion("What details stand out in this memory?", memoryId, null);
});
document.getElementById("ai-terms-check").addEventListener("change", event => {
  document.getElementById("ai-terms-continue").disabled = !event.currentTarget.checked;
});
document.getElementById("ai-terms-continue").addEventListener("click", acceptAiTerms);
document.getElementById("ai-terms-not-now").addEventListener("click", closeAiTerms);
document.getElementById("ai-terms-signout").addEventListener("click", signOutFromAiTerms);
document.querySelectorAll("[data-ai-question]").forEach(button =>
  button.addEventListener("click", () => {
    askAiQuestion(button.dataset.aiQuestion);
  })
);
document.getElementById("ai-question-form").addEventListener("submit", event => {
  event.preventDefault();
  const input = document.getElementById("ai-question");
  const question = input.value.trim();
  if (!question) return;
  input.value = "";
  askAiQuestion(question);
});
document.getElementById("new-collection").addEventListener("click", () => {
  document.getElementById("collection-form").reset();
  document.getElementById("collection-name").setCustomValidity("");
  collectionDialog.showModal();
  document.getElementById("collection-name").focus();
});
document.querySelectorAll("[data-close-collection]").forEach(button =>
  button.addEventListener("click", () => collectionDialog.close())
);
document.getElementById("collection-name").addEventListener("input", event =>
  event.target.setCustomValidity("")
);
document.getElementById("collection-form").addEventListener("submit", async event => {
  event.preventDefault();
  const input = document.getElementById("collection-name");
  const name = input.value.trim();
  if (!name) return;
  try {
    const result = await MemoirApi.request("/api/collections", {
      method: "POST",
      body: JSON.stringify({ name }),
    });
    data.collections.push(result.name);
    renderMemories();
    collectionDialog.close();
  } catch (error) {
    input.setCustomValidity(error.message);
    input.reportValidity();
  }
});
const legacyAskerDialog = document.getElementById("legacy-asker-dialog");
document.getElementById("add-legacy-asker").addEventListener("click", () => {
  document.getElementById("legacy-asker-form").reset();
  document.getElementById("legacy-asker-status").textContent = "";
  legacyAskerDialog.showModal();
  document.getElementById("legacy-asker-email").focus();
});
document.querySelectorAll("[data-close-legacy-asker]").forEach(button =>
  button.addEventListener("click", () => legacyAskerDialog.close())
);
document.getElementById("legacy-asker-form").addEventListener("submit", async event => {
  event.preventDefault();
  const input = document.getElementById("legacy-asker-email");
  const status = document.getElementById("legacy-asker-status");
  const submit = event.currentTarget.querySelector('[type="submit"]');
  submit.disabled = true;
  status.textContent = "";
  try {
    const result = await MemoirApi.request("/api/legacy/askers", {
      method: "POST",
      body: JSON.stringify({ email: input.value.trim() }),
    });
    legacyAskerDialog.close();
    selectedLegacyAskerId = result.asker.id;
    await loadLegacyPolicy(result.asker.id);
  } catch (error) {
    status.textContent = error.message;
    if (error.status === 401) showError(error);
  } finally {
    submit.disabled = false;
  }
});
document.getElementById("save-legacy-schedule").addEventListener("click", saveLegacySchedule);
document.getElementById("profile-form").addEventListener("submit", async event => {
  event.preventDefault();
  const name = document.getElementById("profile-name").value.trim();
  try {
    const result = await MemoirApi.request("/api/profile", {
      method: "PUT",
      body: JSON.stringify({ name }),
    });
    profile = result.user;
    const firstName = profile.name.trim().split(/\s+/)[0];
    document.getElementById("greeting").textContent = salutation + ", " + firstName + ".";
    document.getElementById("sidebar-name").textContent = profile.name;
    document.getElementById("profile-status").textContent = "Your name has been updated.";
  } catch (error) {
    document.getElementById("profile-status").textContent = error.message;
  }
});
document.getElementById("sign-out").addEventListener("click", async () => {
  try {
    await MemoirApi.request("/api/signout", { method: "POST" });
    window.location.href = "signin.html";
  } catch (error) {
    showError(error);
  }
});

initialize();
