"""Weather integration for the Beijing travel assistant."""

from src.weather.client import (
    WeatherDay,
    WeatherError,
    WeatherReport,
    day_for,
    fetch_weather,
    weather_code_text,
)

__all__ = [
    "WeatherDay",
    "WeatherError",
    "WeatherReport",
    "day_for",
    "fetch_weather",
    "weather_code_text",
]