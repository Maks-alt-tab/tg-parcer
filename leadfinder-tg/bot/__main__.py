"""Позволяет запускать пакет как `python -m bot`."""
from .main import main
import asyncio

if __name__ == "__main__":
    asyncio.run(main())
