"""Read-only summary for the ModPi iPhone widget: GET /api/widget, public (no sign-in).

It carries only the figures the Dashboard already shows, as plain numbers: solar to house, Epever
input, grid, house, battery and today's kWh. No device ids, names, addresses or history. A figure
that is missing, stale or offline is null, never guessed, and never a partial sum.

Contract (the widget reads exactly this):
  ts          ms, newest reading that is used (fresh readings only)
  solarW      the three inverters added together (1000 watt, Garden, 600 watt), null unless all three are live
  chargingW   Epever panel input (battery charging), not taken off solarW
  gridW       + import, - export (the meter's own sign)
  loadW       house: grid plus solar to house, null unless both are live
  batteryV    Epever battery volts
  batteryPct  Epever state of charge, 0 to 100
  batteryW    + charging; battery volts x the Epever's charging amps (the Epever does not see the 600 watt inverter's draw)
  todayKwh    {generated, imported, exported}; generated is the three inverters' energy today
"""
import math

INVERTERS = ("inverter-1000", "garage-inverter", "inverter-600")  # as the Dashboard's total solar to house
GRID_STALE_MS = 60000


def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _round(value, digits):
    return None if value is None else round(value, digits)


def _plug_power(plugs, slug):
    for device in (plugs or {}).get("devices", ()):
        if device.get("id") == slug:
            power = _num(device.get("power_w"))
            ts = _num(device.get("ts"))
            if device.get("stale") or device.get("online") is False or power is None or ts is None:
                return None, None
            return power, ts
    return None, None


def build(now, live, plugs, epever, inverter_wh, import_wh, export_wh):
    """live: Store.live(); plugs: Ewelink.latest(); epever: Epever.latest() or None;
    inverter_wh: {slug: Wh today or None}; import_wh/export_wh: today's meter energy or None."""
    seen = []

    grid = None
    latest = (live or {}).get("latest")
    if latest and not live.get("stale") and now - latest["ts"] <= GRID_STALE_MS:
        grid = _num(latest.get("value"))
        if grid is not None:
            seen.append(latest["ts"])

    powers = [_plug_power(plugs, slug) for slug in INVERTERS]
    solar = None
    if all(p is not None for p, _ in powers):
        solar = sum(p for p, _ in powers)
        seen += [t for _, t in powers]

    volts = pct = amps = pv = None
    if epever and not epever.get("stale"):
        values = epever.get("values") or {}
        volts, pct, amps, pv = (_num(values.get(k)) for k in ("batt_v", "soc", "batt_a", "pv_w"))
        stamp = _num(epever.get("observed_at"))
        if stamp is not None and any(v is not None for v in (volts, pct, amps, pv)):
            seen.append(stamp)

    if not seen:
        return None
    if pct is not None:
        pct = min(100.0, max(0.0, pct))

    generated = None
    if all(inverter_wh.get(slug) is not None for slug in INVERTERS):
        generated = sum(inverter_wh[slug] for slug in INVERTERS) / 1000
    return {
        "ts": int(max(seen)),
        "solarW": _round(solar, 1),
        "chargingW": _round(pv, 1),
        "gridW": _round(grid, 1),
        "loadW": _round(grid + solar, 1) if grid is not None and solar is not None else None,
        "batteryV": _round(volts, 2),
        "batteryPct": _round(pct, 0),
        "batteryW": _round(volts * amps, 1) if volts is not None and amps is not None else None,
        "todayKwh": {"generated": _round(generated, 2),
                     "imported": _round(import_wh / 1000, 2) if import_wh is not None else None,
                     "exported": _round(export_wh / 1000, 2) if export_wh is not None else None},
    }
