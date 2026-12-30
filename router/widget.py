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


def day_ok(elapsed_s, covered_s):
    """A day counts only if the house meter was read for nearly all of it: at most a tenth, or ten
    minutes early in the day, may be missing. Otherwise its total would read low."""
    return covered_s > 0 and elapsed_s - covered_s <= max(elapsed_s * 0.1, 600)


def house_wh(meter, elapsed_s, inverter_wh):
    """Energy the house used: grid import less export, plus the three inverters. None if any part is unknown.
    meter: Store.energy(); inverter_wh: one Wh figure or None per inverter."""
    if meter is None or not day_ok(elapsed_s, meter["coverage_s"]) or any(wh is None for wh in inverter_wh):
        return None
    return max(0.0, meter["import_wh"] - meter["export_wh"] + sum(inverter_wh))


def _day(day):
    """(date, house Wh or None, imported Wh or None); older two-part days still work."""
    return day[0], day[1], day[2] if len(day) > 2 else None


def build_week(now, days, previous_days=None, yesterday_same_time_wh=None):
    """GET /api/widget/week, public like /api/widget. days: [(date "YYYY-MM-DD", house Wh or None,
    imported Wh or None)], oldest first, today last and still counting. A day with gaps is null and
    is left out of totalKwh, and daysCounted says how many days the total holds. None when no day
    is known. The comparison fields are additions; the original fields keep their meaning so the
    installed Android widget keeps working. Averages and the highest day use finished days only,
    todayVsYesterday compares today so far with yesterday at the same UK time (never a full
    yesterday), and previousWeek is null unless both weeks have at least five counted days."""
    days = [_day(day) for day in days]
    known = [wh for _, wh, _ in days if wh is not None]
    if not known:
        return None
    finished = [(date, wh) for date, wh, _ in days[:-1] if wh is not None]
    today_wh = days[-1][1] if days else None
    delta = None if today_wh is None or yesterday_same_time_wh is None else today_wh - yesterday_same_time_wh
    previous = [_day(day) for day in previous_days] if previous_days else []
    previous_known = [wh for _, wh, _ in previous if wh is not None]
    previous_week = None
    if len(known) >= 5 and len(previous_known) >= 5:
        previous_week = {"totalKwh": round(sum(previous_known) / 1000, 2),
                         "totalWh": round(sum(previous_known)),
                         "daysCounted": len(previous_known),
                         "averageKwhPerDay": round(sum(previous_known) / len(previous_known) / 1000, 2),
                         "averageWhPerDay": round(sum(previous_known) / len(previous_known))}
    highest = max(finished, key=lambda day: day[1]) if finished else None
    # Whole-Wh twins of every kWh figure (Gareth, 30 Dec: House energy in Wh). The kWh fields are
    # rounded to two decimals, i.e. 10 Wh steps, so converting them back in the page would show
    # 940 Wh for 945 Wh imported; the Wh fields carry the unrounded totals. kWh fields keep their
    # exact meaning for the installed Android widget.
    return {"ts": int(now), "totalKwh": round(sum(known) / 1000, 2), "totalWh": round(sum(known)),
            "daysCounted": len(known),
            "days": [{"date": date, "kwh": _round(None if wh is None else wh / 1000, 2),
                      "wh": _round(wh, 0),
                      "importedKwh": _round(None if imported is None else imported / 1000, 2),
                      "importedWh": _round(imported, 0)}
                     for date, wh, imported in days],
            "averageKwhPerDay": _round(sum(wh for _, wh in finished) / len(finished) / 1000, 2) if finished else None,
            "averageWhPerDay": _round(sum(wh for _, wh in finished) / len(finished), 0) if finished else None,
            "averageDaysCounted": len(finished),
            "todayVsYesterday": {
                "todayKwh": _round(None if today_wh is None else today_wh / 1000, 2),
                "todayWh": _round(today_wh, 0),
                "yesterdayKwh": _round(None if yesterday_same_time_wh is None else yesterday_same_time_wh / 1000, 2),
                "yesterdayWh": _round(yesterday_same_time_wh, 0),
                "deltaKwh": _round(None if delta is None else delta / 1000, 2),
                "deltaWh": _round(delta, 0),
                "deltaPct": _round(delta / yesterday_same_time_wh * 100, 1)
                            if delta is not None and yesterday_same_time_wh else None},
            "previousWeek": previous_week,
            "highestDay": {"date": highest[0], "kwh": round(highest[1] / 1000, 2),
                           "wh": round(highest[1])} if highest else None}
