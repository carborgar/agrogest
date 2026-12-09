"""Parseo de AEMET contra una respuesta de ejemplo con el formato real (Alcalá del Río, 41005).

`forecast_41005.json` es la salida esperada. Si un cambio la altera a propósito, se regenera
y se revisa el diff del JSON: así se ve exactamente qué cambia para el usuario.
"""
import json
from pathlib import Path

import pytest

from weather.aemet.parsers import _periodo_range, build_days, parse_diaria, parse_horaria

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_forecast_matches_the_expected_output():
    days = build_days(parse_horaria(load("aemet_horaria_41005.json")), parse_diaria(load("aemet_diaria_41005.json")))
    assert days == load("forecast_41005.json")


def test_days_without_horaria_have_no_hours():
    days = build_days([], parse_diaria(load("aemet_diaria_41005.json")))
    assert len(days) == 7
    assert all(d["hours"] == [] for d in days)


def test_summary_comes_from_the_diaria_and_hours_from_the_horaria():
    days = build_days(parse_horaria(load("aemet_horaria_41005.json")), parse_diaria(load("aemet_diaria_41005.json")))
    today = days[0]
    assert (today["min_temp"], today["max_temp"], today["max_wind_speed"]) == (12.0, 23.0, 20.0)
    assert today["hours"][0]["hour"] == "07:00" and today["hours"][0]["temperature"] == 14.0   # el dato de AEMET
    assert [len(d["hours"]) for d in days] == [17, 24, 0, 0, 0, 0, 0]


def _horaria(*dias):
    return [{"prediccion": {"dia": list(dias)}}]


def test_horaria_cut_short_keeps_only_its_hours_and_nothing_made_up():
    dia = {"fecha": "2026-12-11T00:00:00",
           "temperatura": [{"value": "3", "periodo": "00"}, {"value": "2", "periodo": "02"}],
           "vientoAndRachaMax": [{"velocidad": ["4"], "direccion": ["N"], "periodo": "00"}]}
    hours = parse_horaria(_horaria(dia))
    assert [h["hour"] for h in hours] == ["00:00", "02:00"]   # la 01 no se interpola
    assert hours[1]["wind_speed"] is None and hours[1]["temperature"] == 2.0
    assert hours[1]["precipitation_probability"] is None and hours[1]["level"] is None
    assert hours[0]["precipitation"] is None and hours[0]["wind_gusts"] is None


def test_rain_block_past_midnight_also_covers_the_next_day():
    dia1 = {"fecha": "2026-12-10T00:00:00", "temperatura": [{"value": "9", "periodo": h} for h in ("20", "23")],
            "probPrecipitacion": [{"value": "40", "periodo": "2002"}]}
    dia2 = {"fecha": "2026-12-11T00:00:00", "temperatura": [{"value": "8", "periodo": h} for h in ("00", "01", "02")]}
    probs = {h["datetime"]: h["precipitation_probability"] for h in parse_horaria(_horaria(dia1, dia2))}
    assert probs == {"2026-12-10T20:00": 40, "2026-12-10T23:00": 40,
                     "2026-12-11T00:00": 40, "2026-12-11T01:00": 40, "2026-12-11T02:00": None}


def test_calm_wind_is_zero_but_missing_wind_is_none():
    calm = {"fecha": "2026-12-14T00:00:00", "viento": [{"direccion": "C", "velocidad": 0, "periodo": "00-24"}],
            "probPrecipitacion": [{"value": 0, "periodo": "00-24"}], "temperatura": {"maxima": 18, "minima": 4}}
    missing = {"fecha": "2026-12-15T00:00:00", "viento": [], "probPrecipitacion": [], "temperatura": {}}
    calm_day, missing_day = parse_diaria([{"prediccion": {"dia": [calm, missing]}}])
    assert calm_day["max_wind_speed"] == 0.0 and calm_day["level"] == "ok"
    assert missing_day["max_wind_speed"] is None and missing_day["max_precipitation_probability"] is None
    assert missing_day["level"] is None and missing_day["treatment_ok"] is None
    assert (missing_day["max_temp"], missing_day["min_temp"]) == (None, None)
    assert missing_day["total_precipitation"] is None and missing_day["icon"] is None


def test_zero_degrees_is_a_temperature_not_a_missing_value():
    dia = {"fecha": "2026-12-14T00:00:00", "temperatura": {"maxima": 0, "minima": -3}}
    assert parse_diaria([{"prediccion": {"dia": [dia]}}])[0]["max_temp"] == 0.0


@pytest.mark.parametrize("raw", [None, [], {}, [{"prediccion": {}}]])
def test_empty_or_unexpected_answers_give_no_days(raw):
    assert parse_horaria(raw) == [] and parse_diaria(raw) == []


@pytest.mark.parametrize("periodo,expected", [
    ("0814", (8, 14)), ("2000", (20, 24)), ("2002", (20, 2)), ("00-06", (0, 6)), ("07", (7, 8)),
    ("", None), (None, None), ("xx", None), ("08xx", (8, 9)),
])
def test_periodo_range(periodo, expected):
    assert _periodo_range(periodo) == expected


def test_litres_of_the_day_only_when_the_horaria_has_all_24_hours():
    days = build_days(parse_horaria(load("aemet_horaria_41005.json")), parse_diaria(load("aemet_diaria_41005.json")))
    assert days[0]["total_precipitation"] is None          # hoy desde las 07: no hay total del día
    assert days[1]["total_precipitation"] == round(sum(h["precipitation"] for h in days[1]["hours"]), 1)
    assert days[2]["total_precipitation"] is None          # sin horaria: AEMET no da litros


def test_inappreciable_rain_is_not_turned_into_litres():
    dia = {"fecha": "2026-12-10T00:00:00", "precipitacion": [{"value": "Ip", "periodo": "16"}]}
    assert parse_horaria(_horaria(dia))[0]["precipitation"] == 0.0
