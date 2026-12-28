// Outage alert rules and push encryption. Run: node tests/check_outage_alerts.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import crypto from "node:crypto";
const source = readFileSync(new URL("../alerts/worker.js", import.meta.url), "utf8");
const w = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

const T0 = Date.UTC(2026, 11, 27, 19, 20), STEP = 120000;
// Plays a list of check results; deliver says whether a phone accepted each alert.
function play(kinds, deliver = () => true) {
  let state = w.START; const out = [];
  kinds.forEach((kind, i) => {
    const r = w.step(state, kind, T0 + i * STEP);
    state = r.state;
    if (r.message) { const ok = deliver(i); if (ok) state = r.delivered; out.push([i, r.message.title, ok, r.message.body]); }
  });
  return { state, out, titles: out.filter((o) => o[2]).map((o) => [o[0], o[1]]) };
}
const n = (kind, count) => Array(count).fill(kind);

// What each answer means
assert.equal(w.classify(200, { ok: true }), "ok");
assert.equal(w.classify(503, { ok: false }), "stale");
assert.equal(w.classify(530, null), "offline");
assert.equal(w.classify(0, null), "offline");
assert.equal(w.classify(502, null), "site");
assert.equal(w.classify(503, { error: "Storage unavailable" }), "site");
assert.equal((await w.check("https://x.test", async () => { throw Error("down"); })).kind, "offline");

// A restart stays quiet; a real outage alerts once, on the third failed check, then says when it is back
assert.deepEqual(play(["ok", "offline", "offline", "ok", "offline", "offline", "ok"]).titles, []);
const outage = play(["ok", ...n("offline", 60), "ok", "ok", "ok"]);
assert.deepEqual(outage.titles, [[3, "ModPi is offline"], [62, "ModPi is back"]]);
assert.match(outage.out[0][3], /Trouble since Sun,? 19:22/);
assert.match(outage.out[1][3], /after 2h 0m/);
// Stopped readings take longer; a changing fault still alerts; a different fault is reported
assert.deepEqual(play(["ok", ...n("stale", 7), "ok"]).titles, []);
assert.deepEqual(play(["ok", ...n("stale", 8)]).titles, [[8, "ModPi has no new readings"]]);
assert.equal(play(["offline", "site", "offline", "site", "offline", "site", "offline", "site"]).titles.length, 1);
assert.deepEqual(play([...n("offline", 4), ...n("stale", 8)]).titles.map((t) => t[1]), ["ModPi is offline", "ModPi has no new readings"]);
// One reminder a day
assert.deepEqual(play(n("offline", 725)).titles, [[2, "ModPi is offline"], [722, "ModPi is still offline"]]);
// An alert nobody received is tried again
assert.deepEqual(play(n("offline", 6), (i) => i >= 4).titles, [[4, "ModPi is offline"]]);

// Encryption: decrypt as the phone would, from RFC 8291, with node's own crypto
const phone = crypto.createECDH("prime256v1"); phone.generateKeys();
const auth = crypto.randomBytes(16);
const sub = { p256dh: phone.getPublicKey().toString("base64url"), auth: auth.toString("base64url") };
const box = Buffer.from(await w.encrypt(sub, "hello £"));
const salt = box.subarray(0, 16), len = box[20], sender = box.subarray(21, 21 + len), sealed = box.subarray(21 + len);
const hk = (ikm, s, info, l) => Buffer.from(crypto.hkdfSync("sha256", ikm, s, info, l));
const ikm = hk(phone.computeSecret(sender), auth, Buffer.concat([Buffer.from("WebPush: info\0"), phone.getPublicKey(), sender]), 32);
const d = crypto.createDecipheriv("aes-128-gcm", hk(ikm, salt, "Content-Encoding: aes128gcm\0", 16), hk(ikm, salt, "Content-Encoding: nonce\0", 12));
d.setAuthTag(sealed.subarray(-16));
const plain = Buffer.concat([d.update(sealed.subarray(0, -16)), d.final()]);
assert.equal(plain.subarray(0, -1).toString(), "hello £"); assert.equal(plain.at(-1), 2);

// Sender signature
const pair = await crypto.webcrypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
const header = await w.vapid({ jwk: await crypto.webcrypto.subtle.exportKey("jwk", pair.privateKey), pub: "k" }, "https://web.push.apple.com/abc", "https://example.com", T0);
const [h, c, s] = header.match(/t=([^,]+)/)[1].split(".");
assert.ok(await crypto.webcrypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pair.publicKey, Buffer.from(s, "base64url"), Buffer.from(`${h}.${c}`)));
assert.equal(JSON.parse(Buffer.from(c, "base64url")).aud, "https://web.push.apple.com");

// Only real push services can be registered
const good = { endpoint: "https://web.push.apple.com/abc", keys: sub };
assert.equal(w.validSub(good), true);
for (const endpoint of ["http://web.push.apple.com/a", "https://evil.test/a", "https://evilpush.apple.com.test/a"]) assert.equal(w.validSub({ ...good, endpoint }), false);
assert.equal(w.validSub(null), false);
console.log("outage alerts: all checks passed");
