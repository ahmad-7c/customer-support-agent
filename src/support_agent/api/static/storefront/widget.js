/* Harbor & Pine support chat widget. Plain JS, no dependencies.
 * Safety: every piece of text is shown with textContent, never as HTML.
 * The only identity is a random client id kept in this browser's localStorage. */
(function () {
  "use strict";

  var script = document.currentScript;
  var base = script && script.src ? new URL(script.src).origin : "";
  var STORAGE_KEY = "hp_chat_client_id";
  var ID_PATTERN = /^[A-Za-z0-9_-]{22,64}$/;
  var POLL_MS = 5000;
  var memoryId = null;

  function newClientId() {
    var bytes = new Uint8Array(24);
    crypto.getRandomValues(bytes);
    var binary = "";
    for (var i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function clientId() {
    try {
      var saved = localStorage.getItem(STORAGE_KEY);
      if (saved && ID_PATTERN.test(saved)) return saved;
      var fresh = newClientId();
      localStorage.setItem(STORAGE_KEY, fresh);
      return fresh;
    } catch (e) {
      if (!memoryId) memoryId = newClientId();
      return memoryId;
    }
  }

  var id = clientId();
  var busy = false;
  var open = false;
  var shown = 0;
  var pollTimer = null;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  var launcher = el("button", "hp-launcher", "\u{1F4AC}");
  launcher.type = "button";
  launcher.setAttribute("aria-label", "Open chat with Harbor & Pine support");
  launcher.setAttribute("aria-expanded", "false");
  launcher.setAttribute("aria-controls", "hp-panel");

  var panel = el("section", "hp-panel");
  panel.id = "hp-panel";
  panel.hidden = true;
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Chat with Harbor & Pine support");

  var head = el("div", "hp-head");
  head.appendChild(el("h2", "hp-title", "Harbor & Pine support"));
  var close = el("button", "hp-close", "\u00D7");
  close.type = "button";
  close.setAttribute("aria-label", "Close chat");
  head.appendChild(close);

  var log = el("div", "hp-log");
  log.setAttribute("role", "log");
  log.setAttribute("aria-live", "polite");
  log.setAttribute("aria-label", "Conversation");

  var form = el("form", "hp-form");
  var input = el("textarea", "hp-input");
  input.rows = 2;
  input.maxLength = 4000;
  input.placeholder = "Type your message";
  input.setAttribute("aria-label", "Your message");
  var send = el("button", "hp-send", "Send");
  send.type = "submit";
  form.appendChild(input);
  form.appendChild(send);

  panel.appendChild(head);
  panel.appendChild(log);
  panel.appendChild(form);
  document.body.appendChild(panel);
  document.body.appendChild(launcher);

  function addMessage(role, text) {
    var bubble = el("div", "hp-msg hp-" + role);
    if (role === "human_agent") bubble.appendChild(el("span", "hp-who", "Support team"));
    bubble.appendChild(document.createTextNode(text));
    log.appendChild(bubble);
    log.scrollTop = log.scrollHeight;
    return bubble;
  }

  function addNote(text) {
    var note = el("div", "hp-note", text);
    log.appendChild(note);
    log.scrollTop = log.scrollHeight;
    return note;
  }

  function render(messages) {
    log.textContent = "";
    for (var i = 0; i < messages.length; i++) addMessage(messages[i].role, messages[i].text);
    shown = messages.length;
  }

  function loadHistory() {
    if (busy) return Promise.resolve();
    return fetch(base + "/chat/history", { cache: "no-store", headers: { "X-Client-Id": id } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (data && !busy && data.messages.length !== shown) render(data.messages);
      })
      .catch(function () {});
  }

  function setBusy(value) {
    busy = value;
    send.disabled = value;
    log.setAttribute("aria-busy", value ? "true" : "false");
  }

  function parseEvents(buffer, onEvent) {
    var parts = buffer.split("\n\n");
    var rest = parts.pop();
    parts.forEach(function (block) {
      var name = "";
      var data = "";
      block.split("\n").forEach(function (line) {
        if (line.indexOf("event:") === 0) name = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) data += line.slice(5).trim();
      });
      if (name) {
        try { onEvent(name, data ? JSON.parse(data) : null); } catch (e) { /* ignore a bad block */ }
      }
    });
    return rest;
  }

  function sendMessage(text) {
    addMessage("customer", text);
    shown += 1;
    var thinking = addNote("Thinking\u2026");
    setBusy(true);
    var gotMessage = false;
    function finish(failure) {
      if (thinking.parentNode) thinking.parentNode.removeChild(thinking);
      if (failure && !gotMessage) addNote(failure);
      setBusy(false);
      input.focus();
    }
    fetch(base + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: id, message: text }),
    })
      .then(function (response) {
        if (response.status === 429) {
          var wait = response.headers.get("Retry-After") || "a few";
          finish("You are sending messages quickly. Please wait " + wait + " seconds.");
          return null;
        }
        if (!response.ok || !response.body) {
          finish("Sorry, I could not answer right now. Please try again in a moment.");
          return null;
        }
        var reader = response.body.getReader();
        var decoder = new TextDecoder();
        var buffer = "";
        function onEvent(name, data) {
          if (name === "message" && data && typeof data.text === "string") {
            gotMessage = true;
            if (thinking.parentNode) thinking.parentNode.removeChild(thinking);
            addMessage("assistant", data.text);
            shown += 1;
          }
        }
        function pump() {
          return reader.read().then(function (chunk) {
            if (chunk.done) {
              finish("Sorry, the connection dropped. Please try again.");
              return;
            }
            buffer = parseEvents(buffer + decoder.decode(chunk.value, { stream: true }), onEvent);
            return pump();
          });
        }
        return pump();
      })
      .catch(function () {
        finish("Sorry, I could not reach the shop. Check your connection and try again.");
      });
  }

  function setOpen(value) {
    open = value;
    panel.hidden = !value;
    launcher.setAttribute("aria-expanded", value ? "true" : "false");
    if (value) {
      loadHistory().then(function () {
        if (shown === 0 && !busy) addNote("Hi! Ask me about orders, returns or delivery.");
      });
      pollTimer = setInterval(loadHistory, POLL_MS);
      input.focus();
    } else {
      clearInterval(pollTimer);
      launcher.focus();
    }
  }

  launcher.addEventListener("click", function () { setOpen(!open); });
  close.addEventListener("click", function () { setOpen(false); });
  panel.addEventListener("keydown", function (event) {
    if (event.key === "Escape") setOpen(false);
  });
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = input.value.trim();
    if (!text || busy) return;
    input.value = "";
    sendMessage(text);
  });
})();
