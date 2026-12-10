// Page helpers for the content script. A plain script (the content script cannot import
// modules), written so the unit tests can load it in Node.
//
// 1. Path scope: some hosts serve more than the AI chat. Microsoft 365's app host also
//    serves the Microsoft 365 home page and other apps, so the extension only acts on the
//    paths listed for that site in sites.json. The check runs when a message is submitted,
//    not when the page loads: these are single-page apps, so moving from the home page to
//    the chat does not reload the page and a load-time rule would miss it.
// 2. Conversation tracking: which conversation the page is showing, so follow-up context
//    never carries from one conversation to another.
(function (root) {
  const ROOT_PATHS = ["/", "/new", "/app", "/chat", "/chats"]; // where a new chat starts
  const CONTINUE_MS = 15000; // a chat that opens its own address right after the first send

  function pathAllowed(pathname, paths) {
    if (!Array.isArray(paths) || paths.length === 0) return true;
    const p = String(pathname || "/");
    return paths.some((x) => p === x || p.startsWith(x.endsWith("/") ? x : x + "/"));
  }

  /** The paths a host is limited to, or null when the whole site is watched. */
  function scopeFor(host, scope) {
    for (const s of Object.keys(scope || {})) {
      if (host === s || host.endsWith("." + s)) return scope[s];
    }
    return null;
  }

  function inScope(scope, host, pathname) {
    const paths = scopeFor(host, scope);
    return paths === null || pathAllowed(pathname, paths);
  }

  /** Follows the page's address. token() changes when the person moves to another
   * conversation (or reloads); it stays the same while one conversation goes on. The one
   * exception: a new chat that moves from its start address to its own address within
   * seconds of the first message being released is the same conversation. */
  function newTracker(path, id) {
    let last = path;
    let convo = 0;
    let releasedAt = -Infinity;
    function observe(p, now) {
      if (p === last) return;
      const continues = ROOT_PATHS.includes(last) && !ROOT_PATHS.includes(p) && now - releasedAt <= CONTINUE_MS;
      if (!continues) convo += 1;
      last = p;
    }
    return {
      observe,
      token(p, now) {
        observe(p, now);
        return `${id}:${convo}`;
      },
      released(p, now) {
        observe(p, now);
        releasedAt = now;
      },
    };
  }

  root.CaptainPage = { ROOT_PATHS, pathAllowed, scopeFor, inScope, newTracker };
})(globalThis);
