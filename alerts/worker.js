// Outage alerts for ModPi. Runs on Cloudflare, away from the Pi and the house, so it keeps
// working when they go down. Checks /health every two minutes and sends Web Push to the phones
// registered on its private page. Setup and rules: alerts/README.md.

const MIN = 60000;
// Checks in a row (two minutes apart) before an alert. Restarts and short Wi-Fi drops stay quiet.
const NEEDED = { offline: 3, site: 3, stale: 8 };
const ANY_FAULT = 8; // a fault that keeps changing kind still alerts
// Solar meters and the Epever report day and night, so silence is a fault at any hour. In the three
// weeks to 28 Dec 2026 the only gap this would have flagged was the outage itself.
const QUIET_S = 20 * 60; // no reading for this long, seen on QUIET_CHECKS checks in a row
const QUIET_CHECKS = 8; // also gives the meters time to report again after an outage
const RESTART_GAP = 2 * MIN; // start time moved by more than timing jitter
const REMIND = 24 * 60 * MIN;
const PUSH_HOSTS = [".push.apple.com", "fcm.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com"];

const TEXT = {
  offline: ["ModPi is offline", "The Pi, its Wi-Fi or the house internet is down."],
  site: ["ModPi site is down", "The Pi is online but the site on it is not answering properly."],
  stale: ["ModPi has no new readings", "The Pi and site are up, but grid meter readings have stopped."],
};

const SOURCES = { shed: "Shed solar meter", garage: "Garage solar meter", p275: "275 watt solar meter", epever: "Epever" };

// ---- What one check means ----

export function classify(status, body) {
  if (body && typeof body.ok === "boolean") return body.ok ? "ok" : "stale";
  // 530 is Cloudflare's "tunnel not connected"; 521 to 524 are its other cannot-reach-origin errors.
  if (status === 0 || status === 530 || (status >= 521 && status <= 524)) return "offline";
  return "site";
}

export async function check(url, fetcher = fetch) {
  try {
    const res = await fetcher(url, { redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(20000) });
    const text = await res.text();
    let body = null;
    try { body = JSON.parse(text); } catch {}
    return { kind: classify(res.status, body), status: res.status, up: body?.up_s, ages: body?.ages };
  } catch {
    return { kind: "offline", status: 0 };
  }
}

// ---- When to alert. Pure, so it can be tested without waiting for an outage ----

export const START = { kind: "ok", since: 0, count: 0, badSince: null, badCount: 0, alerted: null, alertedAt: 0 };

const clock = (t) => new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/London", weekday: "short", hour: "2-digit", minute: "2-digit" }).format(t);

export function duration(ms) {
  const m = Math.max(1, Math.round(ms / MIN)), h = Math.floor(m / 60), d = Math.floor(h / 24);
  if (d) return `${d}d ${h % 24}h`;
  return h ? `${h}h ${m % 60}m` : `${m}m`;
}

// Returns the new state, plus a message and the state to keep once that message is delivered.
export function step(prev, kind, now) {
  const s = { ...prev };
  if (kind === s.kind) s.count += 1;
  else { s.kind = kind; s.since = now; s.count = 1; }

  if (kind === "ok") {
    if (!s.alerted) { s.badSince = null; s.badCount = 0; return { state: s }; }
    if (s.count < 2) return { state: s };
    return {
      state: s,
      message: { title: "ModPi is back", body: `Working again after ${duration(s.since - s.badSince)}. It went down ${clock(s.badSince)}.` },
      delivered: { ...s, badSince: null, badCount: 0, alerted: null, alertedAt: 0 },
    };
  }

  if (s.badSince === null) s.badSince = now;
  s.badCount += 1;
  const settled = s.count >= NEEDED[kind];
  const first = !s.alerted && (settled || s.badCount >= ANY_FAULT);
  const changed = s.alerted && s.alerted !== kind && settled;
  const remind = s.alerted === kind && now - s.alertedAt >= REMIND;
  if (!first && !changed && !remind) return { state: s };
  const [title, body] = TEXT[kind];
  return {
    state: s,
    message: { title: remind ? title.replace(" is ", " is still ").replace(" has ", " still has ") : title, body: `${body} Trouble since ${clock(s.badSince)}.` },
    delivered: { ...s, alerted: kind, alertedAt: now },
  };
}

const list = (ids) => ids.map((id) => SOURCES[id]).join(", ").replace(/, ([^,]*)$/, " and $1");

// Everything one check can lead to: the outage rules above, a restart, and single sources going quiet.
// Each alert has apply(), which gives the state to keep once that alert is delivered.
export function plan(prev, result, now) {
  const main = step(prev, result.kind, now), alerts = [];
  const state = { ...main.state, readings: { ...prev.readings } };

  if (Number.isFinite(result.up)) {
    const boot = now - result.up * 1000;
    if (prev.boot && boot - prev.boot > RESTART_GAP) state.restarted = { boot, seen: now };
    state.boot = boot;
  }
  if (state.restarted && now - state.restarted.seen > 60 * MIN) state.restarted = null;

  const restart = state.restarted && `The Pi restarted ${clock(state.restarted.boot)}.`;
  if (main.message) {
    const back = result.kind === "ok" && restart;
    alerts.push({
      message: back ? { ...main.message, body: `${main.message.body} ${restart}` } : main.message,
      apply: (s) => ({ ...s, ...main.delivered, boot: s.boot, readings: s.readings, restarted: back ? null : s.restarted }),
    });
  } else if (restart && result.kind === "ok" && state.count >= 2) {
    alerts.push({ message: { title: "ModPi restarted", body: `${restart} It is working normally.` }, apply: (s) => ({ ...s, restarted: null }) });
  }

  const stopped = [], back = [];
  for (const id of Object.keys(SOURCES)) {
    const age = result.ages?.[id];
    if (!Number.isFinite(age)) continue; // not reachable or not known: leave it as it was
    const r = { quiet: 0, fresh: 0, alerted: false, ...state.readings[id] };
    if (age > QUIET_S) { r.quiet += 1; r.fresh = 0; } else { r.fresh += 1; r.quiet = 0; }
    state.readings[id] = r;
    if (!r.alerted && r.quiet >= QUIET_CHECKS) stopped.push(id);
    if (r.alerted && r.fresh >= 2) back.push(id);
  }
  const mark = (ids, alerted) => (s) => ({ ...s, readings: { ...s.readings, ...Object.fromEntries(ids.map((id) => [id, { ...s.readings[id], alerted }])) } });
  if (stopped.length) alerts.push({ message: { title: "ModPi readings stopped", body: `Nothing from the ${list(stopped)} for over 30 minutes. The Pi is online.` }, apply: mark(stopped, true) });
  if (back.length) alerts.push({ message: { title: "ModPi readings are back", body: `Reporting again: ${list(back)}.` }, apply: mark(back, false) });
  return { state, alerts };
}

// ---- Web Push (RFC 8291 encryption, RFC 8292 sender identity) ----

const utf8 = (s) => new TextEncoder().encode(s);
const b64 = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const join = (...parts) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
};
const P256 = (name) => ({ name, namedCurve: "P-256" });

async function hkdf(secret, salt, info, length) {
  const key = await crypto.subtle.importKey("raw", secret, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt, info }, key, length * 8));
}

export async function encrypt(sub, text) {
  const phone = unb64(sub.p256dh);
  const mine = await crypto.subtle.generateKey(P256("ECDH"), true, ["deriveBits"]);
  const myPublic = new Uint8Array(await crypto.subtle.exportKey("raw", mine.publicKey));
  const shared = new Uint8Array(await crypto.subtle.deriveBits(
    { name: "ECDH", public: await crypto.subtle.importKey("raw", phone, P256("ECDH"), false, []) }, mine.privateKey, 256));
  const secret = await hkdf(shared, unb64(sub.auth), join(utf8("WebPush: info\0"), phone, myPublic), 32);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await crypto.subtle.importKey("raw", await hkdf(secret, salt, utf8("Content-Encoding: aes128gcm\0"), 16), "AES-GCM", false, ["encrypt"]);
  const iv = await hkdf(secret, salt, utf8("Content-Encoding: nonce\0"), 12);
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, join(utf8(text), new Uint8Array([2]))));
  return join(salt, new Uint8Array([0, 0, 16, 0, myPublic.length]), myPublic, sealed);
}

export async function vapid(keys, endpoint, contact, now) {
  const head = b64(utf8(JSON.stringify({ typ: "JWT", alg: "ES256" })));
  const claims = b64(utf8(JSON.stringify({ aud: new URL(endpoint).origin, exp: Math.floor(now / 1000) + 12 * 3600, sub: contact })));
  const key = await crypto.subtle.importKey("jwk", keys.jwk, P256("ECDSA"), false, ["sign"]);
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, utf8(`${head}.${claims}`));
  return `vapid t=${head}.${claims}.${b64(sig)}, k=${keys.pub}`;
}

async function get(db, key) {
  const row = await db.prepare("SELECT v FROM kv WHERE k = ?").bind(key).first();
  return row ? JSON.parse(row.v) : null;
}
const put = (db, key, value) => db.prepare("INSERT INTO kv (k, v) VALUES (?1, ?2) ON CONFLICT (k) DO UPDATE SET v = ?2")
  .bind(key, JSON.stringify(value)).run();

// The sending key is made here on first use, so it is never in the repo or typed anywhere.
async function pushKeys(db) {
  const saved = await get(db, "vapid");
  if (saved) return saved;
  const pair = await crypto.subtle.generateKey(P256("ECDSA"), true, ["sign", "verify"]);
  const made = { jwk: await crypto.subtle.exportKey("jwk", pair.privateKey), pub: b64(await crypto.subtle.exportKey("raw", pair.publicKey)) };
  await db.prepare("INSERT OR IGNORE INTO kv (k, v) VALUES ('vapid', ?)").bind(JSON.stringify(made)).run();
  return get(db, "vapid");
}

const note = (db, text, now) => db.prepare("INSERT INTO events (ts, text) VALUES (?, ?)").bind(now, text).run();

// Sends to every registered phone and returns how many accepted it. Phones that unsubscribed are dropped.
async function notify(env, message, now) {
  const { results: subs } = await env.DB.prepare("SELECT * FROM subs").all();
  if (!subs.length) return 0;
  const keys = await pushKeys(env.DB);
  const sent = await Promise.all(subs.map(async (sub) => {
    try {
      const res = await fetch(sub.endpoint, {
        method: "POST",
        headers: { "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", TTL: "86400", Urgency: "high",
          Authorization: await vapid(keys, sub.endpoint, env.ORIGIN, now) },
        body: await encrypt(sub, JSON.stringify(message)),
        signal: AbortSignal.timeout(15000),
      });
      if (res.status === 404 || res.status === 410) {
        await env.DB.prepare("DELETE FROM subs WHERE endpoint = ?").bind(sub.endpoint).run();
        await note(env.DB, "A phone stopped accepting alerts and was removed", now);
      } else if (!res.ok) {
        await note(env.DB, `Push service refused an alert (${res.status})`, now);
      }
      return res.ok;
    } catch { return false; }
  }));
  return sent.filter(Boolean).length;
}

async function run(env, now) {
  const result = await check(env.HEALTH_URL);
  const { state, alerts } = plan((await get(env.DB, "state")) || START, result, now);
  let next = state;
  // An alert counts only once a phone's push service has taken it; otherwise the next check tries again.
  for (const { message, apply } of alerts) {
    if (!await notify(env, message, now)) continue;
    next = apply(next);
    await note(env.DB, `${message.title}. ${message.body}`, now);
  }
  await put(env.DB, "state", { ...next, checked: now, status: result.status });
}

// ---- The private page: status, turn alerts on, send a test ----

const PAGE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ModPi alerts</title>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="robots" content="noindex">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="ModPi alerts">
<meta name="theme-color" content="#0b1220"><link rel="manifest" href="manifest.json"><link rel="apple-touch-icon" href="icon.png">
<style>body{margin:0;background:#0b1220;color:#e8eef8;font:17px/1.45 -apple-system,system-ui,sans-serif}
main{max-width:34rem;margin:auto;padding:max(2rem,env(safe-area-inset-top)) 1.2rem 3rem}h1{font-size:1.5rem;margin:0 0 1rem}
#now{font-size:1.2rem;font-weight:600;padding:1rem;border-radius:12px;background:#16213a}#now small{display:block;font-weight:400;font-size:.9rem;color:#9fb0cc}
.ok{border-left:6px solid #35c46a}.bad{border-left:6px solid #ff6b5e}button{width:100%;min-height:50px;margin-top:.8rem;border:0;border-radius:12px;font:600 1rem system-ui;background:#3b82f6;color:#fff}
button.quiet{background:#24324f}button:disabled{opacity:.5}ol{padding-left:1.3rem}#msg{min-height:1.5em;color:#ffd27a}h2{font-size:1rem;margin:2rem 0 .5rem}
li{margin:.4rem 0}#log{list-style:none;padding:0;color:#c3cfe4;font-size:.93rem}[hidden]{display:none}</style></head><body><main>
<h1>ModPi alerts</h1><div id="now">Checking</div>
<section id="install" hidden><h2>Add this to your Home Screen first</h2><p>iPhone only allows alerts from a page on the Home Screen.</p>
<ol><li>Open this page in Safari and tap Share.</li><li>Tap Add to Home Screen, then Add.</li><li>Open ModPi alerts from the Home Screen and turn alerts on.</li></ol></section>
<section id="controls"><button id="on">Turn on alerts on this phone</button><button id="test" class="quiet" hidden>Send a test alert</button></section>
<p id="msg" role="status"></p><h2>Recent alerts</h2><ul id="log"></ul></main><script>
const $=id=>document.getElementById(id),uk=t=>new Date(t).toLocaleString("en-GB",{timeZone:"Europe/London",weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const words={ok:"Working normally",offline:"Offline",site:"Site is down",stale:"No new readings"};
async function api(path,body){const r=await fetch(path,body===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
if(!r.ok)throw Error((await r.json().catch(()=>({}))).error||"Something went wrong");return r.json()}
async function refresh(){try{const s=await api("status"),late=!s.checked||Date.now()-s.checked>600000,box=$("now");box.className=s.kind==="ok"&&!late&&!s.stopped?"ok":"bad";
box.textContent=late?"Checks have stopped":s.kind==="ok"&&s.stopped?"Online, but nothing from: "+s.stopped:words[s.kind];const d=document.createElement("small");
d.textContent=(s.checked?"Last checked "+uk(s.checked)+" UK time. ":"")+s.phones+(s.phones===1?" phone":" phones")+" set up.";box.append(d);
$("log").replaceChildren(...(s.events.length?s.events:[{text:"None yet"}]).map(e=>{const li=document.createElement("li");li.textContent=(e.ts?uk(e.ts)+": ":"")+e.text;return li}))}
catch(e){$("now").textContent="Could not load the status"}}
const isOn=()=>{$("on").hidden=true;$("test").hidden=false};
async function start(){refresh();setInterval(refresh,60000);
if(!("PushManager" in window)){$("controls").hidden=true;if(/iPhone|iPad/.test(navigator.userAgent)||navigator.maxTouchPoints>1)$("install").hidden=false;else $("msg").textContent="This browser cannot receive alerts.";return}
const reg=await navigator.serviceWorker.register("sw.js");const old=await reg.pushManager.getSubscription();
if(old&&Notification.permission==="granted"){await api("subscribe",old.toJSON());isOn()}}
$("on").onclick=async()=>{$("on").disabled=true;try{if(await Notification.requestPermission()!=="granted")throw Error("Notifications are blocked. Allow them for ModPi alerts in Settings.");
const reg=await navigator.serviceWorker.ready,{key}=await api("key");const sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});
await api("subscribe",sub.toJSON());isOn();$("msg").textContent="Alerts are on. Send a test to be sure.";refresh()}catch(e){$("msg").textContent=e.message}$("on").disabled=false};
$("test").onclick=async()=>{$("test").disabled=true;try{await api("test",{});$("msg").textContent="Test sent. It should arrive in a few seconds."}catch(e){$("msg").textContent=e.message}$("test").disabled=false;refresh()};
start().catch(e=>{$("msg").textContent=e.message});</script></body></html>`;

const SW = `self.addEventListener("push",e=>{let m={};try{m=e.data.json()}catch{}
e.waitUntil(self.registration.showNotification(m.title||"ModPi alert",{body:m.body||"Open ModPi alerts for details.",icon:"icon.png"}))});
self.addEventListener("notificationclick",e=>{e.notification.close();e.waitUntil(self.clients.matchAll({type:"window"}).then(w=>w.length?w[0].focus():self.clients.openWindow("./")))});`;

const MANIFEST = { name: "ModPi alerts", short_name: "ModPi alerts", start_url: "./", scope: "./", display: "standalone",
  background_color: "#0b1220", theme_color: "#0b1220", icons: [{ src: "icon.png", sizes: "180x180", type: "image/png" }] };

const HEADERS = { "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff" };
const reply = (body, type, status = 200) => new Response(body, { status, headers: { ...HEADERS, "Content-Type": type } });
const json = (value, status = 200) => reply(JSON.stringify(value), "application/json", status);

export function validSub(value) {
  try {
    const url = new URL(value.endpoint), { p256dh, auth } = value.keys;
    return url.protocol === "https:" && PUSH_HOSTS.some((h) => h[0] === "." ? url.hostname.endsWith(h) : url.hostname === h)
      && unb64(p256dh).length === 65 && unb64(auth).length === 16;
  } catch { return false; }
}

async function page(request, env) {
  const prefix = `/${env.PAGE_KEY}/`, { pathname } = new URL(request.url);
  if (!env.PAGE_KEY || !pathname.startsWith(prefix)) return reply("Not found", "text/plain", 404);
  const name = pathname.slice(prefix.length), route = `${request.method} ${name}`, now = Date.now();
  if (route === "GET ") return reply(PAGE, "text/html; charset=utf-8");
  if (route === "GET sw.js") return reply(SW, "text/javascript");
  if (route === "GET manifest.json") return json(MANIFEST);
  if (route === "GET icon.png") return reply(unb64(ICON), "image/png");
  if (route === "GET key") return json({ key: (await pushKeys(env.DB)).pub });
  if (route === "GET status") {
    const state = (await get(env.DB, "state")) || START;
    const phones = (await env.DB.prepare("SELECT COUNT(*) AS n FROM subs").first()).n;
    const { results } = await env.DB.prepare("SELECT ts, text FROM events ORDER BY ts DESC LIMIT 20").all();
    const stopped = Object.keys(SOURCES).filter((id) => state.readings?.[id]?.alerted);
    return json({ kind: state.kind, stopped: list(stopped), checked: state.checked || null, phones, events: results });
  }
  if (route === "POST subscribe") {
    const sub = await request.json().catch(() => null);
    if (!validSub(sub)) return json({ error: "That phone's alert details were not usable" }, 400);
    await env.DB.prepare("INSERT INTO subs (endpoint, p256dh, auth, added) VALUES (?, ?, ?, ?) ON CONFLICT (endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth")
      .bind(sub.endpoint, sub.keys.p256dh, sub.keys.auth, now).run();
    return json({ ok: true });
  }
  if (route === "POST test") {
    const sent = await notify(env, { title: "ModPi test alert", body: "Alerts are working on this phone." }, now);
    if (!sent) return json({ error: "The test could not be sent to any phone" }, 502);
    await note(env.DB, "Test alert sent", now);
    return json({ sent });
  }
  return reply("Not found", "text/plain", 404);
}

export default {
  fetch: page,
  scheduled: (event, env) => run(env, event.scheduledTime),
};

const ICON = "iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAMAAAAKE_YAAAAACVBMVEULEiA7gvb____2PQMiAAABmklEQVR42u3c0ZECMQwEUTX5B30BwAdgY2nO3QnwioJla7FUZWZmZmZmZmb_JnKkr0vzDpbzXnniQW4-L5DczGalQHITG-LU7CmQfJQNeWqIU7O_RPPP1ZCnhjg1vyzR_CM15KkhTw2B6kQ05KkhT_3Jyz6ea1FzEM3NaI6i6fgSLqNpuHCso7kTTQOaG9G0oDn9870FzW1o2tCIHo-mEc1NaFrRiB6NphmN6MFo2tGIHotmABrRoi9HMwKNaNGiRYsWLfpjNEPQ-PEQLVq0aNGi70D7sEb0iDOP16Mr0Sz6GLoSzaKPoSvRfCX60YLecX963Lzn7_HT6D0Hgg6bN51xC0C3H9u85Sjy4xF46nsPun_44vz4RSS6NpjPD0I1vNMT5s3mT5ytoxtm-5bR1YAeM_kZOWO7qG4yL6nbzAvqRvO3V2voRH9xv3f63q7lMUhVnroqT10_K5BcmXuYMjdeZe4Wq8gtbpW5Ly9zM2FF7oDcxK7zJZorcoPsiruaCyR_7q455YnfdNfU0rxP_jIzMzMzMzOzF_0B-b4-XvdNK1IAAAAASUVORK5CYII";
