# Contributing

Reports of a missing or wrong field help most: include the input you used and
what you expected.

```bash
pip install -e . pytest pytest-asyncio respx
pytest -q
```

Tests never call the live API. Never commit an API key.
