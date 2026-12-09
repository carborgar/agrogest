"""Parseo de las predicciones municipales de AEMET (horaria y diaria) al formato de la app.

Regla: solo se guarda lo que da AEMET, como en su web. Un dato que AEMET no da se queda en None
(la pantalla pinta «—»): nunca se rellena con 0, con la hora de al lado ni con una curva.
  - Hora a hora: solo las horas que trae la predicción horaria (hasta donde llega, unas 48 h).
  - Resumen de cada día (los 7): la predicción diaria.
"""
from datetime import date

from weather.treatment_rules import treatment_level, treatment_ok, wind_level

# ── Iconos/labels por código AEMET estadoCielo ────────────────────────
_AEMET_SKY_ICONS = {
    "11": ("fa-sun", "Despejado"),
    "12": ("fa-cloud-sun", "Poco nuboso"),
    "13": ("fa-cloud-sun", "Intervalos nubosos"),
    "14": ("fa-cloud", "Nuboso"),
    "15": ("fa-cloud", "Muy nuboso"),
    "16": ("fa-cloud", "Cubierto"),
    "17": ("fa-cloud", "Nubes altas"),
    "23": ("fa-cloud-drizzle", "Intervalos nubosos con llovizna"),
    "24": ("fa-cloud-drizzle", "Nuboso con llovizna"),
    "25": ("fa-cloud-drizzle", "Muy nuboso con llovizna"),
    "26": ("fa-cloud-drizzle", "Cubierto con llovizna"),
    "33": ("fa-cloud-rain", "Intervalos nubosos con lluvia"),
    "34": ("fa-cloud-rain", "Nuboso con lluvia"),
    "35": ("fa-cloud-rain", "Muy nuboso con lluvia"),
    "36": ("fa-cloud-showers-heavy", "Cubierto con lluvia"),
    "43": ("fa-snowflake", "Intervalos nubosos con nieve escasa"),
    "44": ("fa-snowflake", "Nuboso con nieve escasa"),
    "45": ("fa-snowflake", "Muy nuboso con nieve escasa"),
    "46": ("fa-snowflake", "Cubierto con nieve escasa"),
    "51": ("fa-bolt", "Intervalos nubosos con tormenta"),
    "52": ("fa-bolt", "Nuboso con tormenta"),
    "53": ("fa-bolt", "Muy nuboso con tormenta"),
    "54": ("fa-bolt", "Cubierto con tormenta"),
    "61": ("fa-bolt", "Tormenta con lluvia"),
    "62": ("fa-bolt", "Tormenta con lluvia moderada"),
    "63": ("fa-bolt", "Tormenta con lluvia intensa"),
    "64": ("fa-bolt", "Tormenta con lluvia muy intensa"),
    "71": ("fa-smog", "Niebla"),
    "72": ("fa-smog", "Bruma"),
    "73": ("fa-sun", "Calima"),
    "74": ("fa-snowflake", "Ventisca"),
    "75": ("fa-snowflake", "Nevada con ventisca"),
    "76": ("fa-snowflake", "Nieve"),
    "77": ("fa-snowflake", "Nevada"),
    "81": ("fa-cloud-sun-rain", "Chubascos débiles"),
    "82": ("fa-cloud-sun-rain", "Chubascos moderados"),
    "83": ("fa-cloud-showers-heavy", "Chubascos fuertes"),
    "84": ("fa-bolt", "Chubascos con tormenta"),
}
_ADVERSE_CODES = {
    "23", "24", "25", "26", "33", "34", "35", "36",
    "43", "44", "45", "46", "51", "52", "53", "54",
    "61", "62", "63", "64", "71", "74", "75", "76", "77",
    "81", "82", "83", "84",
}
DAY_NAMES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def sky_info(code: str) -> dict:
    """Convierte código AEMET estadoCielo a icon/label/adverse. Sin código, sin icono."""
    clean = (code or "").rstrip("n").lstrip("0")
    if not clean:
        return {"icon": None, "label": "Sin datos", "adverse": False}
    icon, label = _AEMET_SKY_ICONS.get(clean, ("fa-cloud", "Sin datos"))
    return {"icon": icon, "label": label, "adverse": clean in _ADVERSE_CODES}


def _treatment(rain_prob, wind_kmh) -> dict:
    """Veredicto para tratar; sin probabilidad de lluvia o sin viento no se puede decir nada."""
    if rain_prob is None or wind_kmh is None:
        return {"treatment_ok": None, "level": None}
    return {"treatment_ok": treatment_ok(rain_prob, wind_kmh), "level": treatment_level(rain_prob, wind_kmh)}


def _round(v):
    return round(v, 1) if v is not None else None


# ── Conversión de valores ─────────────────────────────────────────────
def _to_float(v) -> float | None:
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _to_int(v) -> int | None:
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


def _parse_float_precip(v) -> float | None:
    """Convierte valor de precipitación AEMET a float. 'Ip' (inapreciable, < 0,1 mm) → 0: no se da
    una cantidad que AEMET no da (ni se pinta ni suma litros); la probabilidad sigue en su campo."""
    if v in (None, ""):
        return None
    s = str(v).strip()
    if s.lower() in ("ip", "inapreciable"):
        return 0.0
    return _to_float(s)


def _periodo_range(periodo) -> tuple[int, int] | None:
    """(inicio, fin) en horas de un periodo AEMET como '0006', '00-06' o '07' (una hora).

    El fin puede ser menor que el inicio: '2002' va de las 20:00 a las 02:00 del día siguiente.
    """
    p = str(periodo or "").replace("-", "").replace(":", "")
    if len(p) >= 4:
        h_start, h_end = _to_int(p[:2]), _to_int(p[2:4])
        if h_start is not None and h_end is not None:
            return h_start, h_end or 24
    if len(p) >= 2:
        h_start = _to_int(p[:2])
        if h_start is not None:
            return h_start, h_start + 1
    return None


def _block_hours(item: dict) -> tuple[range, range]:
    """(horas de ese día, horas del día siguiente) que cubre el periodo de un dato AEMET."""
    rng = _periodo_range(item.get("periodo", ""))
    if rng is None:
        return range(0), range(0)
    h_start, h_end = rng
    if h_end <= h_start:   # cruza la medianoche
        return range(h_start, 24), range(0, h_end)
    return range(h_start, h_end), range(0)


def _first(values):
    """Primer elemento de una lista de AEMET (p. ej. `velocidad: ["10"]`), o None."""
    try:
        return values[0]
    except (TypeError, IndexError):
        return None


# ── Parseo predicción horaria ─────────────────────────────────────────
def _instant_map(items) -> dict:
    """Valores de una hora exacta (temperatura, humedad). Las horas que no vienen, no están."""
    known = {}
    for item in items:
        hour, value = _to_int(item.get("hora") or item.get("periodo")), _to_float(item.get("value"))
        if hour is not None and value is not None:
            known[hour] = value
    return known


def _precip_map(items) -> dict:
    """mm por hora. El total de un bloque va a su hora de inicio para no inflar el total del día."""
    precip = {}
    for item in items:
        rng = _periodo_range(item.get("periodo", ""))
        value = _parse_float_precip(item.get("value"))
        if rng is not None and value is not None:
            precip[rng[0]] = precip.get(rng[0], 0.0) + value
    return precip


def _prob_maps(items) -> tuple[dict, dict]:
    """Probabilidad de lluvia por hora (cada bloque vale para todas sus horas).

    Devuelve (este día, día siguiente): el bloque '2002' cubre también de 00 a 02 del siguiente.
    """
    prob, carry = {}, {}
    for item in items:
        value = _to_int(item.get("value"))
        if value is not None:
            today, tomorrow = _block_hours(item)
            prob.update(dict.fromkeys(today, value))
            carry.update(dict.fromkeys(tomorrow, value))
    return prob, carry


def _wind_maps(items) -> tuple[dict, dict]:
    """(viento, rachas) por hora. AEMET mezcla en la misma lista datos de viento y de racha."""
    wind, gusts = {}, {}
    for item in items:
        hours, _ = _block_hours(item)
        wind_val = _to_float(_first(item.get("velocidad", [])))
        gust_val = _to_float(item.get("value"))
        if wind_val is not None:
            wind.update(dict.fromkeys(hours, wind_val))
        if gust_val is not None:
            gusts.update(dict.fromkeys(hours, gust_val))
    return wind, gusts


def _sky_map(items) -> dict:
    """Código de cielo por hora; si dos bloques se solapan manda el primero."""
    sky = {}
    for item in items:
        code = item.get("value", "")
        if code:
            for hh in _block_hours(item)[0]:
                sky.setdefault(hh, code)
    return sky


def _hour_entry(fecha: str, hr: int, maps: dict) -> dict:
    sky_code = maps["sky"].get(hr, "")
    sky = sky_info(sky_code)
    p_prob = maps["prob"].get(hr)
    w_kmh = maps["wind"].get(hr)
    hour_str = f"{hr:02d}:00"
    hum = maps["hum"].get(hr)
    return {
        "datetime": f"{fecha}T{hour_str}",
        "date": fecha,
        "hour": hour_str,
        "precipitation": _round(maps["precip"].get(hr)),
        "precipitation_probability": p_prob,
        "wind_speed": _round(w_kmh),
        "wind_gusts": _round(maps["gusts"].get(hr)),
        "wind_level": wind_level(w_kmh) if w_kmh is not None else None,
        "temperature": _round(maps["temp"].get(hr)),
        "humidity": int(hum) if hum is not None else None,
        "weather_code": sky_code,
        "icon": sky["icon"],
        "label": sky["label"],
        "adverse": sky["adverse"],
        **_treatment(p_prob, w_kmh),
    }


def _parse_horaria_dia(fecha: str, dia: dict, prob_carry: dict) -> tuple[list, dict]:
    """(horas del día, probabilidad que pasa al día siguiente)."""
    wind, gusts = _wind_maps(dia.get("vientoAndRachaMax", []))
    prob, carry = _prob_maps(dia.get("probPrecipitacion", []))
    maps = {
        "temp": _instant_map(dia.get("temperatura", [])),
        "hum": _instant_map(dia.get("humedadRelativa", [])),
        "precip": _precip_map(dia.get("precipitacion", [])),
        "prob": {**prob_carry, **prob},
        "wind": wind,
        "gusts": gusts,
        "sky": _sky_map(dia.get("estadoCielo", [])),
    }
    # Solo las horas que AEMET da hora a hora. La probabilidad de lluvia va por bloques de 6 h
    # y no basta para que exista una hora.
    hours = sorted(set(maps["temp"]) | set(maps["hum"]) | set(maps["precip"]) | set(wind) | set(maps["sky"]))
    return [_hour_entry(fecha, hr, maps) for hr in hours], carry


def _dias(raw_list) -> list:
    if not raw_list or not isinstance(raw_list, list):
        return []
    return raw_list[0].get("prediccion", {}).get("dia", [])


def parse_horaria(raw_list) -> list:
    """Predicción horaria de AEMET → lista de horas de todos los días."""
    hours, carry = [], {}
    for dia in _dias(raw_list):
        fecha = (dia.get("fecha") or "")[:10]
        if fecha:
            day_hours, carry = _parse_horaria_dia(fecha, dia, carry)
            hours.extend(day_hours)
        else:
            carry = {}
    return hours


# ── Parseo predicción diaria ──────────────────────────────────────────
def _daily_temps(temp_data) -> tuple[float | None, float | None]:
    """(máxima, mínima), cada una None si AEMET no la da."""
    if not isinstance(temp_data, dict):
        return None, None
    return _to_float(temp_data.get("maxima")), _to_float(temp_data.get("minima"))


def _max_or_none(values):
    """Máximo de los valores que hay, o None si AEMET no da ninguno."""
    known = [v for v in values if v is not None]
    return max(known) if known else None


def _daily_sky_code(items) -> str:
    """Estado del cielo del día: el primero diurno (sin «n») o, si no hay, el primero."""
    codes = [item.get("value", "") for item in items]
    day_codes = [c for c in codes if c and not c.endswith("n")]
    any_codes = [c for c in codes if c]
    return (day_codes or any_codes or [""])[0]


def _parse_diaria_dia(fecha: str, dia: dict) -> dict:
    max_temp, min_temp = _daily_temps(dia.get("temperatura", {}))
    prob_precip = _max_or_none(_to_int(p.get("value")) for p in dia.get("probPrecipitacion", []))
    precips = [_parse_float_precip(p.get("value")) for p in dia.get("precipitacion", [])]
    known_precips = [v for v in precips if v is not None]
    max_wind = _max_or_none(_to_float(w.get("velocidad")) for w in dia.get("viento", []))
    max_gust = _max_or_none(_to_float(r.get("value")) for r in (dia.get("rachaMax") or []) if isinstance(r, dict))
    sky_code = _daily_sky_code(dia.get("estadoCielo", []))
    sky = sky_info(sky_code)
    return {
        "date": fecha,
        "min_temp": _round(min_temp),
        "max_temp": _round(max_temp),
        "max_precipitation_probability": prob_precip,
        "total_precipitation": round(sum(known_precips), 1) if known_precips else None,
        "max_precipitation": _round(_max_or_none(known_precips)),
        "max_wind_speed": _round(max_wind),
        "max_wind_gusts": _round(max_gust),
        "dominant_code": sky_code,
        "icon": sky["icon"],
        "label_weather": sky["label"],
        "adverse": sky["adverse"],
        **_treatment(prob_precip, max_wind),
        "wind_level": wind_level(max_wind) if max_wind is not None else None,
        "sunrise": dia.get("orto") or None,
        "sunset": dia.get("ocaso") or None,
    }


def parse_diaria(raw_list) -> list:
    """Predicción diaria de AEMET → un resumen por día."""
    return [_parse_diaria_dia(fecha, dia) for dia in _dias(raw_list)
            if (fecha := (dia.get("fecha") or "")[:10])]


# ── Unión de horaria y diaria ─────────────────────────────────────────
_EMPTY_SUMMARY = {
    "min_temp": None, "max_temp": None, "max_precipitation_probability": None,
    "total_precipitation": None, "max_precipitation": None, "max_wind_speed": None,
    "max_wind_gusts": None, "dominant_code": "", "icon": None, "label_weather": "Sin datos",
    "adverse": False, "treatment_ok": None, "level": None, "wind_level": None,
    "sunrise": None, "sunset": None,
}


def _day_label(d_str: str) -> str:
    year, month, day_num = map(int, d_str.split("-"))
    return f"{DAY_NAMES[date(year, month, day_num).weekday()]} {day_num}"


def _litres_from_hours(entry: dict) -> None:
    """La diaria no trae litros. Si la horaria trae las 24 horas del día con su dato, el total
    del día es la suma de lo que da AEMET; si falta alguna hora, no se da un total parcial."""
    hours = entry["hours"]
    precips = [h["precipitation"] for h in hours]
    if entry["total_precipitation"] is not None or len(hours) != 24 or None in precips:
        return
    entry["total_precipitation"] = round(sum(precips), 1)
    entry["max_precipitation"] = round(max(precips), 1)


def build_days(hourly_list: list, daily_summary: list) -> list:
    """Une la diaria (resumen de cada día) con la horaria (horas de los días que la traen).

    El resumen sale solo de la diaria; si la diaria no trae un día, su resumen queda vacío.
    Las horas salen solo de la horaria: un día sin horaria va sin horas, y uno al que la
    horaria llega a medias lleva solo las horas que trae.
    """
    by_date: dict[str, list] = {}
    for h in hourly_list:
        by_date.setdefault(h["date"], []).append(h)
    summary = {d["date"]: d for d in daily_summary}
    days = []
    for d_str in sorted(set(by_date) | set(summary))[:7]:
        entry = {**_EMPTY_SUMMARY, **summary.get(d_str, {"date": d_str})}
        entry["label"] = _day_label(d_str)
        entry["hours"] = by_date.get(d_str, [])
        _litres_from_hours(entry)
        days.append(entry)
    return days
