"""External destination data providers."""
from .open_meteo import OpenMeteoClient
from .frankfurter import FrankfurterClient

__all__ = ["OpenMeteoClient", "FrankfurterClient"]
