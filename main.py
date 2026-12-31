<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ActGPT</title>
<style>
  :root {
    --red: #ff2a2a;
    --red-dim: #8a1414;
    --bg: #0a0a0a;
    --panel: #121212;
    --panel-2: #181818;
    --line: #262626;
    --muted: #9a9a9a;
    --text: #ececec;
  }
  * { box-sizing: border-box; }
  html, body {
    height: 100%; margin: 0; padding: 0;
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  }
  body { display: flex; }

  /* ---------- Barre latérale ---------- */
  #sidebar {
    width: 260px; min-width: 260px; height: 100vh; height: 100dvh;
    background: var(--panel); border-right: 1px solid var(--line);
    display: flex; flex-direction: column;
    transition: margin-left .2s ease;
  }
  #sidebar.collapsed { margin-left: -260px; }
  #sidebar-header {
    display: flex; align-items: center; gap: 8px;
    padding: 14px 12px; border-bottom: 1px solid var(--line);
  }
  #sidebar-header .crown { font-size: 18px; }
  #sidebar-header h1 { font-size: 15px; margin: 0; font-weight: 700; letter-spacing: .5px; }
  #new-chat-btn {
    margin: 10px 12px; padding: 10px 12px;
    background: linear-gradient(180deg, #2a0808, #1a0404);
    border: 1px solid var(--red-dim); color: var(--text);
    border-radius: 8px; cursor: pointer; font-size: 13px;
    display: flex; align-items: center; gap: 8px; font-weight: 600;
  }
  #new-chat-btn:hover { border-color: var(--red); }
  #conv-list { flex: 1; overflow-y: auto; padding: 4px 8px; }
  .conv-item {
    display: flex; align-items: center; justify-content: space-between;
    padding: 9px 10px; border-radius: 7px; margin-bottom: 2px;
    cursor: pointer; font-size: 13px; color: var(--muted);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .conv-item:hover { background: var(--panel-2); color: var(--text); }
  .conv-item.active { background: var(--panel-2); color: var(--text); border-left: 2px solid var(--red); }
  .conv-item .del {
    opacity: 0; font-size: 12px; color: var(--muted); padding: 2px 6px;
  }
  .conv-item:hover .del { opacity: 1; }
  .conv-item .del:hover { color: var(--red); }
  #sidebar-footer { padding: 10px 12px; border-top: 1px solid var(--line); font-size: 11px; color: var(--muted); }

  /* ---------- Zone principale ---------- */
  #main { flex: 1; display: flex; flex-direction: column; height: 100vh; height: 100dvh; min-width: 0; }
  #topbar {
    display: flex; align-items: center; gap: 10px;
    padding: 10px 16px; border-bottom: 1px solid var(--line);
    background: var(--panel);
  }
  #menu-toggle {
    background: none; border: none; color: var(--text); font-size: 18px; cursor: pointer;
    padding: 4px 8px; border-radius: 6px;
  }
  #menu-toggle:hover { background: var(--panel-2); }
  #model-select {
    background: var(--panel-2); color: var(--text); border: 1px solid var(--line);
    border-radius: 18px; padding: 8px 12px; font-size: 13px; cursor: pointer;
    min-width: 0; max-width: 75%; text-overflow: ellipsis;
  }

  #log { flex: 1; overflow-y: auto; padding: 18px 0 8px; }
  .msg-row { max-width: 820px; margin: 0 auto; padding: 10px 20px; display: flex; gap: 12px; }
  .msg-row.user { flex-direction: row-reverse; }
  .bubble { max-width: 78%; padding: 12px 14px; border-radius: 12px; font-size: 14.5px; line-height: 1.55; }
  .msg-row.user .bubble { background: var(--red-dim); color: #fff; border-bottom-right-radius: 3px; }
  .msg-row.assistant .bubble { background: var(--panel-2); border: 1px solid var(--line); border-bottom-left-radius: 3px; }
  .bubble img.att { max-width: 160px; max-height: 160px; border-radius: 8px; display: block; margin-bottom: 6px; }
  .bubble p { margin: 0 0 8px; }
  .bubble p:last-child { margin-bottom: 0; }

  .code-block { position: relative; background: #060606; border: 1px solid var(--line); border-radius: 8px; margin: 8px 0; overflow: hidden; }
  .code-block .code-head {
    display: flex; justify-content: space-between; align-items: center;
    padding: 6px 10px; background: #0e0e0e; border-bottom: 1px solid var(--line);
    font-size: 11px; color: var(--muted); font-family: monospace;
  }
  .code-block .code-actions button {
    background: none; border: 1px solid var(--line); color: var(--muted);
    border-radius: 5px; padding: 3px 8px; font-size: 11px; cursor: pointer; margin-left: 6px;
  }
  .code-block .code-actions button:hover { color: var(--text); border-color: var(--red); }
  .code-block pre { margin: 0; padding: 12px; overflow-x: auto; font-size: 12.5px; }
  .code-block code { font-family: "SF Mono", Consolas, monospace; color: #e8e8e8; }

  .speak-btn {
    background: none; border: none; color: var(--muted); cursor: pointer;
    font-size: 13px; margin-top: 6px; padding: 2px 0;
  }
  .meta { color: var(--muted); font-size: 11.5px; margin-left: 10px; }
  .bubble { overflow-wrap: anywhere; min-width: 0; }
  .bubble p code { background: #060606; border: 1px solid var(--line); border-radius: 5px; padding: 1px 5px; color: #ff7a4d; font-size: 13px; }
  .speak-btn:hover { color: var(--red); }

  .status-line {
    max-width: 820px; margin: 0 auto; padding: 4px 20px 4px 20px;
    font-size: 12.5px; color: var(--muted); font-style: italic;
    display: flex; align-items: center; gap: 8px;
  }
  .status-line .dot-anim { display: inline-flex; gap: 3px; }
  .status-line .dot-anim span {
    width: 4px; height: 4px; border-radius: 50%; background: var(--red);
    animation: blink 1.2s infinite ease-in-out;
  }
  .status-line .dot-anim span:nth-child(2) { animation-delay: .2s; }
  .status-line .dot-anim span:nth-child(3) { animation-delay: .4s; }
  @keyframes blink { 0%, 80%, 100% { opacity: .2; } 40% { opacity: 1; } }

  #composer {
    max-width: 820px; margin: 0 auto; width: 100%;
    padding: 10px 20px 18px;
  }
  #img-preview { display: flex; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
  #img-preview .thumb { position: relative; width: 56px; height: 56px; }
  #img-preview .thumb img { width: 100%; height: 100%; object-fit: cover; border-radius: 8px; border: 1px solid var(--line); }
  #img-preview .thumb .rm {
    position: absolute; top: -6px; right: -6px; background: var(--red); color: #fff;
    border-radius: 50%; width: 18px; height: 18px; font-size: 11px; line-height: 18px;
    text-align: center; cursor: pointer; border: none;
  }
  #input-bar {
    display: flex; align-items: flex-end; gap: 8px;
    background: var(--panel-2); border: 1px solid var(--line); border-radius: 14px;
    padding: 8px 10px;
  }
  #input-bar button.icon-btn {
    background: none; border: none; color: var(--muted); font-size: 17px; cursor: pointer;
    padding: 6px 8px; border-radius: 8px; flex-shrink: 0;
  }
  #input-bar button.icon-btn:hover { color: var(--text); background: var(--panel); }
  #input-bar button.icon-btn.recording { color: var(--red); }
  #textbox {
    flex: 1; background: transparent; border: none; outline: none; resize: none;
    color: var(--text); font-size: 16px; max-height: 160px; padding: 8px 4px; font-family: inherit;
  }
  #send-btn {
    background: var(--red); border: none; color: #fff; width: 34px; height: 34px;
    border-radius: 50%; cursor: pointer; font-size: 15px; flex-shrink: 0;
  }
  #send-btn:disabled { background: var(--red-dim); cursor: not-allowed; }
  #hint { text-align: center; font-size: 11px; color: var(--muted); margin-top: 8px; }

  ::-webkit-scrollbar { width: 8px; }
  ::-webkit-scrollbar-thumb { background: var(--line); border-radius: 4px; }

  @media (max-width: 720px) {
    #sidebar { position: fixed; z-index: 20; }
    #sidebar:not(.collapsed) { margin-left: 0; }
    #sidebar.collapsed { margin-left: -260px; }
    .bubble { max-width: 90%; }
  }
</style>
</head>
<body>

<div id="sidebar">
  <div id="sidebar-header">
    <span class="crown">👑</span>
    <h1>ActGPT</h1>
  </div>
  <button id="new-chat-btn">+ Nouvelle conversation</button>
  <div id="conv-list"></div>
  <div id="sidebar-footer">Historique stocké dans ton navigateur</div>
</div>

<div id="main">
  <div id="topbar">
    <button id="menu-toggle">☰</button>
    <select id="model-select">
      <option value="primary">Modèle principal</option>
      <option value="fallback">Modèle de secours</option>
    </select>
  </div>

  <div id="log"></div>

  <div id="composer">
    <div id="img-preview"></div>
    <div id="input-bar">
      <button type="button" class="icon-btn" id="attach-btn" title="Ajouter des photos (5 max)">＋</button>
      <input type="file" id="file-input" accept="image/*" multiple hidden>
      <textarea id="textbox" rows="1" placeholder="Écris ton message…"></textarea>
      <button type="button" class="icon-btn" id="mic-btn" title="Dicter">🎙️</button>
      <button type="button" id="send-btn" title="Envoyer">➤</button>
    </div>
    <div id="hint">Photos uniquement (5 max) · pas de vidéos</div>
  </div>
</div>

<script>
(function () {
  "use strict";

  const MAX_IMAGES = 5;
  const STORE_KEY = "actgpt_conversations_v1";

  const sidebar = document.getElementById("sidebar");
  const menuToggle = document.getElementById("menu-toggle");
  const newChatBtn = document.getElementById("new-chat-btn");
  const convList = document.getElementById("conv-list");
  const log = document.getElementById("log");
  const textbox = document.getElementById("textbox");
  const sendBtn = document.getElementById("send-btn");
  const attachBtn = document.getElementById("attach-btn");
  const fileInput = document.getElementById("file-input");
  const imgPreview = document.getElementById("img-preview");
  const micBtn = document.getElementById("mic-btn");
  const modelSelect = document.getElementById("model-select");

  let pendingImages = []; // photos en attente d'envoi (data URL)
  let conversations = {};
  let currentId = null;
  let sending = false;

  // ---------- stockage local ----------
  function loadStore() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      conversations = raw ? JSON.parse(raw) : {};
    } catch (e) { conversations = {}; }
  }
  function saveStore() {
    try { localStorage.setItem(STORE_KEY, JSON.stringify(conversations)); }
    catch (e) {
      // Stockage du navigateur plein : on garde les textes, sans les photos
      const sansPhotos = JSON.stringify(conversations, (cle, v) =>
        v && v.type === "image_url" ? { type: "text", text: "[photo]" } : v);
      try { localStorage.setItem(STORE_KEY, sansPhotos); } catch (e2) {}
    }
  }
  function newConversation() {
    const id = "c" + Date.now();
    conversations[id] = { title: "Nouvelle conversation", messages: [] };
    currentId = id;
    saveStore();
    renderSidebar();
    renderLog();
  }
  function deriveTitle(text) {
    const t = (text || "").trim().replace(/\s+/g, " ");
    return t.length > 0 ? (t.length > 36 ? t.slice(0, 36) + "…" : t) : "Nouvelle conversation";
  }

  function renderSidebar() {
    convList.innerHTML = "";
    const ids = Object.keys(conversations).sort((a, b) => b.localeCompare(a));
    for (const id of ids) {
      const conv = conversations[id];
      const item = document.createElement("div");
      item.className = "conv-item" + (id === currentId ? " active" : "");
      const label = document.createElement("span");
      label.textContent = conv.title || "Nouvelle conversation";
      label.style.overflow = "hidden";
      label.style.textOverflow = "ellipsis";
      const del = document.createElement("span");
      del.className = "del";
      del.textContent = "✕";
      del.title = "Supprimer";
      del.addEventListener("click", (e) => {
        e.stopPropagation();
        delete conversations[id];
        saveStore();
        if (currentId === id) {
          const remaining = Object.keys(conversations);
          if (remaining.length) { currentId = remaining[0]; }
          else { newConversation(); return; }
        }
        renderSidebar();
        renderLog();
      });
      item.appendChild(label);
      item.appendChild(del);
      item.addEventListener("click", () => {
        currentId = id;
        if (innerWidth <= 720) sidebar.classList.add("collapsed");
        renderSidebar();
        renderLog();
      });
      convList.appendChild(item);
    }
  }

  // ---------- affichage des messages ----------
  function escapeHtml(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function renderMarkdownish(text) {
    // Sépare le texte et les blocs de code délimités par ```.
    const frag = document.createDocumentFragment();
    const lines = text.split("\n");
    let inCode = false, lang = "", buf = [], textBuf = [];

    function flushText() {
      const t = textBuf.join("\n").trim();
      if (t) {
        const p = document.createElement("p");
        p.innerHTML = escapeHtml(t)
          .replace(/`([^`\n]+)`/g, "<code>$1</code>")
          .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
          .replace(/\n/g, "<br>");
        frag.appendChild(p);
      }
      textBuf = [];
    }
    function flushCode() {
      const code = buf.join("\n");
      const block = document.createElement("div");
      block.className = "code-block";
      const head = document.createElement("div");
      head.className = "code-head";
      const langLabel = document.createElement("span");
      langLabel.textContent = lang || "code";
      const actions = document.createElement("span");
      actions.className = "code-actions";
      const copyBtn = document.createElement("button");
      copyBtn.textContent = "Copier";
      copyBtn.addEventListener("click", () => {
        navigator.clipboard?.writeText(code).catch(() => {});
        copyBtn.textContent = "Copié !";
        setTimeout(() => (copyBtn.textContent = "Copier"), 1500);
      });
      const dlBtn = document.createElement("button");
      dlBtn.textContent = "Télécharger";
      dlBtn.addEventListener("click", () => {
        const blob = new Blob([code], { type: "text/plain" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "code." + (lang || "txt");
        a.click();
        URL.revokeObjectURL(url);
      });
      actions.appendChild(copyBtn);
      actions.appendChild(dlBtn);
      head.appendChild(langLabel);
      head.appendChild(actions);
      const pre = document.createElement("pre");
      const codeEl = document.createElement("code");
      codeEl.textContent = code;
      pre.appendChild(codeEl);
      block.appendChild(head);
      block.appendChild(pre);
      frag.appendChild(block);
      buf = [];
    }

    for (const line of lines) {
      const fence = line.match(/^```(.*)$/);
      if (fence) {
        if (!inCode) { flushText(); inCode = true; lang = fence[1].trim(); }
        else { flushCode(); inCode = false; lang = ""; }
        continue;
      }
      if (inCode) buf.push(line);
      else textBuf.push(line);
    }
    if (inCode) flushCode();
    flushText();
    return frag;
  }

  function addMessageEl(role, text, images, meta) {
    const row = document.createElement("div");
    row.className = "msg-row " + role;
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    if (images && images.length) {
      for (const src of images) {
        const img = document.createElement("img");
        img.className = "att";
        img.src = src;
        bubble.appendChild(img);
      }
    }
    bubble.appendChild(renderMarkdownish(text || ""));
    row.appendChild(bubble);
    log.appendChild(row);

    if (role === "assistant" && text) {
      const speakBtn = document.createElement("button");
      speakBtn.className = "speak-btn";
      speakBtn.textContent = "🔊 Écouter";
      speakBtn.addEventListener("click", () => {
        try {
          const u = new SpeechSynthesisUtterance(text.replace(/```[\s\S]*?```/g, " code "));
          u.lang = "fr-FR";
          speechSynthesis.cancel();
          speechSynthesis.speak(u);
        } catch (e) {}
      });
      const wrap = document.createElement("div");
      wrap.style.maxWidth = "820px";
      wrap.style.margin = "-4px auto 0";
      wrap.style.padding = "0 20px 0 20px";
      wrap.appendChild(speakBtn);
      if (meta && meta.model) {
        const info = document.createElement("span");
        info.className = "meta";
        info.textContent = [meta.model, meta.tokens && meta.tokens + " tokens", meta.seconds + " s"].filter(Boolean).join(" · ");
        wrap.appendChild(info);
      }
      log.appendChild(wrap);
    }

    log.scrollTop = log.scrollHeight;
    return row;
  }

  function renderLog() {
    log.innerHTML = "";
    const conv = conversations[currentId];
    if (!conv) return;
    for (const m of conv.messages) {
      const role = m.role === "user" ? "user" : "assistant";
      let text = "", images = [];
      if (Array.isArray(m.content)) {
        for (const part of m.content) {
          if (part.type === "text") text += part.text;
          else if (part.type === "image_url") images.push(part.image_url.url);
        }
      } else {
        text = m.content || "";
      }
      addMessageEl(role, text, images, m.meta);
    }
  }

  let statusEl = null;
  function showStatus(text) {
    clearStatus();
    statusEl = document.createElement("div");
    statusEl.className = "status-line";
    const span = document.createElement("span");
    span.textContent = text;
    const dots = document.createElement("span");
    dots.className = "dot-anim";
    dots.innerHTML = "<span></span><span></span><span></span>";
    statusEl.appendChild(span);
    statusEl.appendChild(dots);
    log.appendChild(statusEl);
    log.scrollTop = log.scrollHeight;
  }
  function clearStatus() {
    if (statusEl) { statusEl.remove(); statusEl = null; }
  }

  // ---------- images ----------
  function renderImgPreview() {
    imgPreview.innerHTML = "";
    pendingImages.forEach((dataUrl, i) => {
      const thumb = document.createElement("div");
      thumb.className = "thumb";
      const img = document.createElement("img");
      img.src = dataUrl;
      const rm = document.createElement("button");
      rm.className = "rm";
      rm.textContent = "✕";
      rm.addEventListener("click", () => {
        pendingImages.splice(i, 1);
        renderImgPreview();
      });
      thumb.appendChild(img);
      thumb.appendChild(rm);
      imgPreview.appendChild(thumb);
    });
  }

  // Réduit la photo (1280 px max, JPEG) pour un envoi rapide
  async function reduirePhoto(fichier) {
    const url = URL.createObjectURL(fichier);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const ratio = Math.min(1, 1280 / Math.max(img.naturalWidth, img.naturalHeight));
      const toile = document.createElement("canvas");
      toile.width = Math.max(1, Math.round(img.naturalWidth * ratio));
      toile.height = Math.max(1, Math.round(img.naturalHeight * ratio));
      const ctx = toile.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, toile.width, toile.height);
      ctx.drawImage(img, 0, 0, toile.width, toile.height);
      return toile.toDataURL("image/jpeg", 0.8);
    } finally { URL.revokeObjectURL(url); }
  }

  attachBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const files = Array.from(fileInput.files || []).filter(f => f.type.startsWith("image/"));
    for (const f of files) {
      if (pendingImages.length >= MAX_IMAGES) break;
      let dataUrl;
      try { dataUrl = await reduirePhoto(f); }
      catch (e) { alert("Photo illisible : " + f.name); continue; }
      pendingImages.push(dataUrl);
    }
    fileInput.value = "";
    renderImgPreview();
  });

  // ---------- dictée vocale ----------
  let recognizing = false;
  let recognition = null;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SR) {
    recognition = new SR();
    recognition.lang = "fr-FR";
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.onresult = (e) => {
      const transcript = Array.from(e.results).map(r => r[0].transcript).join(" ");
      textbox.value = (textbox.value ? textbox.value + " " : "") + transcript;
      autoResize();
    };
    recognition.onend = () => { recognizing = false; micBtn.classList.remove("recording"); };
    recognition.onerror = () => { recognizing = false; micBtn.classList.remove("recording"); };
  }
  micBtn.addEventListener("click", () => {
    if (!recognition) { alert("La dictée vocale n'est pas supportée par ce navigateur."); return; }
    if (recognizing) { recognition.stop(); return; }
    recognizing = true;
    micBtn.classList.add("recording");
    recognition.start();
  });

  // ---------- hauteur automatique du champ ----------
  function autoResize() {
    textbox.style.height = "auto";
    textbox.style.height = Math.min(textbox.scrollHeight, 160) + "px";
  }
  textbox.addEventListener("input", autoResize);
  textbox.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });
  sendBtn.addEventListener("click", send);

  // ---------- envoi ----------
  function buildUserContent(text, images) {
    if (!images.length) return text;
    const content = [];
    if (text) content.push({ type: "text", text });
    for (const dataUrl of images) content.push({ type: "image_url", image_url: { url: dataUrl } });
    return content;
  }

  async function send() {
    if (sending) return;
    const text = textbox.value.trim();
    if (!text && pendingImages.length === 0) return;
    if (!currentId || !conversations[currentId]) newConversation();

    const conv = conversations[currentId];
    const userContent = buildUserContent(text, pendingImages);
    // "messages" = ce qui est affiché ; "contexte" = ce qui est envoyé au modèle (compressé si besoin)
    if (!conv.contexte) conv.contexte = conv.messages.map(({ role, content }) => ({ role, content }));
    conv.messages.push({ role: "user", content: userContent });
    conv.contexte.push({ role: "user", content: userContent });
    if (conv.messages.length === 1) conv.title = deriveTitle(text || "Photo");
    saveStore();
    renderSidebar();
    addMessageEl("user", text, pendingImages.slice());

    textbox.value = "";
    autoResize();
    pendingImages = [];
    renderImgPreview();

    sending = true;
    sendBtn.disabled = true;
    showStatus("💭 Réflexion…");

    try {
      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: conv.contexte, model: modelSelect.value }),
      });
      if (!res.ok || !res.body) throw new Error("Réponse serveur invalide (" + res.status + ")");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let finalText = "", meta = null, echec = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const events = buf.split("\n\n");
        buf = events.pop();
        for (const chunk of events) {
          if (!chunk.trim()) continue;
          const lines = chunk.split("\n");
          let event = "message", data = "{}";
          for (const line of lines) {
            if (line.startsWith("event: ")) event = line.slice(7).trim();
            else if (line.startsWith("data: ")) data = line.slice(6);
          }
          let parsed;
          try { parsed = JSON.parse(data); } catch (e) { continue; }

          if (event === "status") {
            showStatus(parsed.text);
          } else if (event === "compressed") {
            conv.contexte = parsed.messages;
            saveStore();
          } else if (event === "final") {
            finalText = parsed.text;
            meta = { model: parsed.model, tokens: parsed.tokens, seconds: parsed.seconds };
          } else if (event === "error") {
            finalText = "❌ " + parsed.text;
            echec = true;
          }
        }
      }

      clearStatus();
      if (!finalText) throw new Error("connexion coupée avant la réponse");
      conv.messages.push({ role: "assistant", content: finalText, meta });
      if (!echec) conv.contexte.push({ role: "assistant", content: finalText });
      saveStore();
      // L'utilisateur a pu ouvrir une autre conversation pendant l'attente
      if (conversations[currentId] === conv) addMessageEl("assistant", finalText, [], meta);
    } catch (err) {
      clearStatus();
      addMessageEl("assistant", "❌ Erreur réseau : " + err.message);
    } finally {
      sending = false;
      sendBtn.disabled = false;
    }
  }

  // ---------- ouverture de la barre latérale ----------
  menuToggle.addEventListener("click", () => sidebar.classList.toggle("collapsed"));
  newChatBtn.addEventListener("click", () => {
    if (innerWidth <= 720) sidebar.classList.add("collapsed");
    newConversation();
  });
  if (innerWidth <= 720) sidebar.classList.add("collapsed");

  // Affiche les vrais noms des modèles configurés sur le serveur
  fetch("/api/config").then((r) => r.json()).then((c) => {
    modelSelect.options[0].textContent = c.primary;
    modelSelect.options[1].textContent = c.fallback;
  }).catch(() => {});

  // ---------- démarrage ----------
  loadStore();
  const ids = Object.keys(conversations);
  if (ids.length) {
    currentId = ids.sort((a, b) => b.localeCompare(a))[0];
  } else {
    newConversation();
  }
  renderSidebar();
  renderLog();
})();
</script>
</body>
</html>
