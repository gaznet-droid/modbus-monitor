# Outage alerts

`worker.js` runs on Cloudflare as the Worker `modpi-watch`, in Gareth's own account, so it keeps
working when the Pi or the house goes down. Nothing here runs on the Pi.

Every two minutes it reads the public `/health` page and sends a push notification to each phone
that has been set up:

| What it finds | Alert after |
| --- | --- |
| Pi, Wi-Fi or house internet down (no answer, or Cloudflare 530 or 521 to 524) | 3 checks in a row, about 5 minutes |
| Pi online, site not answering properly | 3 checks in a row, about 5 minutes |
| Site up, grid meter readings stopped | 8 checks in a row, about 15 minutes |
| Shed, Garage or 275 watt solar meter, or the Epever, silent for 20 minutes | 8 checks in a row, so about 35 minutes of silence |
| The Pi has restarted | once it is answering again; part of the "back" message after an outage |

It also says when things are working again, and repeats an outage alert once a day while it lasts.
An alert that no phone accepted is tried again at the next check. The solar meters and Epever
report day and night (checked over the three weeks to 28 December 2026), so darkness needs no
exception. It does not watch the smart plugs or the Home tab sensors.

The restart and single-source alerts use `up_s` (seconds since the Pi started) and `ages` (seconds
since each source was last heard from) in `/health`. Without them only the first three rows apply.

## Phones

Alerts are switched on from a private page whose address holds a key. The key is the Worker
secret `PAGE_KEY`; this repository is public, so never write the address here. On an iPhone, open
the page in Safari, add it to the Home Screen, open it from there and tap the button.

## Deploying

A push to `main` does not deploy this. Upload `worker.js` as an ES module Worker with these
bindings, and a `*/2 * * * *` cron trigger:

- `DB`: D1 database `modpi-watch`, set up with `schema.sql`. It also holds the push sending key,
  made on first use. Deleting it means setting up every phone again.
- `HEALTH_URL`: the ModPi health page.
- `ORIGIN`: the Worker's own https address, which push services ask for as a contact.
- `PAGE_KEY`: secret, long and random.

Test the rules and the push encryption with `node tests/check_outage_alerts.mjs`.
