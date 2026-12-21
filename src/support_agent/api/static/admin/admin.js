// Support desk admin page. Builds every element with createElement + textContent only:
// customer text is untrusted and must never be parsed as markup (CSP blocks inline script too).
// The admin token lives in sessionStorage only (gone when the tab closes) and is sent as the
// X-Admin-Token header; it is never put in a URL, cookie or localStorage.
"use strict";

(function () {
  const TOKEN_KEY = "supportAdminToken";
  const STAFF_KEY = "supportAdminStaff";
  const $ = (id) => document.getElementById(id);
  let currentConversation = null;

  function token() { return sessionStorage.getItem(TOKEN_KEY); }
  function staff() { return sessionStorage.getItem(STAFF_KEY) || ""; }

  function setStatus(message, ok) {
    const el = $("status");
    el.textContent = message || "";
    el.className = ok ? "ok" : "";
  }

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function when(iso) {
    return iso ? new Date(iso).toLocaleString() : "";
  }

  async function api(method, path, body) {
    const headers = { "X-Admin-Token": token() || "" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      method: method,
      headers: headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
    });
    if (response.status === 401) {
      signOut();
      throw new Error("The admin token was refused. Sign in again.");
    }
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const data = await response.json();
        if (typeof data.detail === "string") detail = data.detail;
      } catch (ignored) { /* not JSON */ }
      throw new Error(response.status + ": " + detail);
    }
    return response.json();
  }

  function describe(request) {
    const p = request.payload || {};
    if (request.kind === "refund") {
      return "amount: " + (Number(p.amount_cents) / 100).toFixed(2) + "\nreason: " + (p.reason || "");
    }
    if (request.kind === "address_change") return "new address: " + (p.new_address || "");
    return "";
  }

  function button(label, className, onClick) {
    const b = el("button", label, className);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  async function decide(request, approve) {
    const order = request.order_number;
    if (approve) {
      if (!window.confirm("Approve and EXECUTE the " + request.kind + " of order " + order + " now?")) return;
      const result = await api("POST", "/admin/approvals/" + request.id + "/approve", { decided_by: staff() });
      setStatus(result.status === "executed"
        ? "Executed " + request.kind + " for " + order + "."
        : "The store refused: " + (result.error || "unknown reason"), result.status === "executed");
    } else {
      const note = window.prompt("Reason for rejecting the " + request.kind + " of order " + order + ":");
      if (!note) return;
      await api("POST", "/admin/approvals/" + request.id + "/reject", { decided_by: staff(), note: note });
      setStatus("Rejected " + request.kind + " for " + order + ".", true);
    }
    await refresh();
  }

  function renderApprovals(requests) {
    const body = $("approvals");
    body.replaceChildren();
    if (!requests.length) {
      const row = el("tr");
      const cell = el("td", "Nothing waiting for approval.");
      cell.colSpan = 6;
      row.append(cell);
      body.append(row);
      return;
    }
    for (const r of requests) {
      const row = el("tr");
      row.append(el("td", when(r.created_at)), el("td", r.order_number), el("td", r.kind),
        el("td", describe(r), "details"), el("td", r.customer_reason));
      const actions = el("td");
      actions.append(
        button("Approve", "approve", () => decide(r, true).catch((e) => setStatus(e.message))),
        button("Reject", "reject", () => decide(r, false).catch((e) => setStatus(e.message))),
      );
      if (r.conversation_id) {
        actions.append(button("Chat", "", () => openConversation(r.conversation_id).catch((e) => setStatus(e.message))));
      }
      row.append(actions);
      body.append(row);
    }
  }

  function renderEscalations(escalations) {
    const body = $("escalations");
    body.replaceChildren();
    if (!escalations.length) {
      const row = el("tr");
      const cell = el("td", "No open escalations.");
      cell.colSpan = 4;
      row.append(cell);
      body.append(row);
      return;
    }
    for (const e of escalations) {
      const row = el("tr");
      const open = el("td");
      open.append(button("Open chat", "", () => openConversation(e.conversation_id).catch((x) => setStatus(x.message))));
      row.append(el("td", when(e.created_at)), el("td", e.channel), el("td", e.reason), open);
      body.append(row);
    }
  }

  async function openConversation(id) {
    const data = await api("GET", "/admin/conversations/" + encodeURIComponent(id));
    currentConversation = data.id;
    $("conversation").hidden = false;
    $("conversation-id").textContent = data.id + " (" + data.channel + ", " + data.status + ")";
    const list = $("transcript");
    list.replaceChildren();
    for (const m of data.messages) {
      const item = el("li", null, m.role);
      item.append(el("span", m.role.replace("_", " "), "role"), el("span", m.content));
      item.title = when(m.created_at);
      list.append(item);
    }
  }

  async function sendReply(event) {
    event.preventDefault();
    if (!currentConversation) return;
    const text = $("reply-text").value.trim();
    if (!text) return;
    await api("POST", "/admin/conversations/" + currentConversation + "/reply", { author: staff(), text: text });
    $("reply-text").value = "";
    setStatus("Reply stored.", true);
    await openConversation(currentConversation);
  }

  async function resolveConversation() {
    if (!currentConversation) return;
    if (!window.confirm("Resolve this conversation and hand it back to the AI agent?")) return;
    await api("POST", "/admin/conversations/" + currentConversation + "/resolve");
    setStatus("Conversation resolved.", true);
    await openConversation(currentConversation);
    await refresh();
  }

  async function refresh() {
    const [approvals, escalations] = await Promise.all([
      api("GET", "/admin/approvals?status=pending"),
      api("GET", "/admin/escalations?status=open"),
    ]);
    renderApprovals(approvals);
    renderEscalations(escalations);
  }

  function showSignedIn(signedIn) {
    $("login").hidden = signedIn;
    $("session").hidden = !signedIn;
    $("desk").hidden = !signedIn;
    $("staff-name").textContent = signedIn ? staff() : "";
  }

  function signOut() {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(STAFF_KEY);
    currentConversation = null;
    $("conversation").hidden = true;
    showSignedIn(false);
  }

  $("login").addEventListener("submit", (event) => {
    event.preventDefault();
    sessionStorage.setItem(TOKEN_KEY, $("token").value);
    sessionStorage.setItem(STAFF_KEY, $("staff").value.trim());
    $("token").value = "";
    showSignedIn(true);
    refresh().then(() => setStatus("", true)).catch((e) => setStatus(e.message));
  });
  $("logout").addEventListener("click", signOut);
  $("refresh").addEventListener("click", () => refresh().catch((e) => setStatus(e.message)));
  $("reply-form").addEventListener("submit", (e) => sendReply(e).catch((x) => setStatus(x.message)));
  $("resolve").addEventListener("click", () => resolveConversation().catch((e) => setStatus(e.message)));

  if (token()) {
    showSignedIn(true);
    refresh().catch((e) => setStatus(e.message));
  } else {
    showSignedIn(false);
  }
})();
