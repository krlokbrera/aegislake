# Contributing to AegisLake

Use a branch based on current main and open a pull request. Keep changes reviewable and include a synthetic regression case that demonstrates the behavior before and after the change.

```bash
python -m pip install -e ".[dev,azure]"
ruff check src tests scripts
pytest --cov=aegislake --cov-report=term-missing
pip-audit
aegislake watch --once --demo --inbox examples/operations --output runs
```

Use Python 3.11 and 3.12 for the CI matrix. OpenSSL enables the loopback HTTPS test. The tests use fixtures and require no live service credentials. For UI changes, inspect the offline and locally served dashboards at desktop and mobile widths. Check an empty queue, filters, keyboard navigation, export, refresh and evidence links.

Keep network destinations opt-in. Preserve the alert schema or version breaking changes. Explain the effect of any new rule on alert volume, privacy and false positives. Keep calibration data separate from later evaluation. Report whether a connector was tested with fixtures, staging or a live deployment.

Only share sanitized observations and synthetic inputs. Never commit private reports, logs, account identifiers, review ledgers, webhook URLs, secrets or customer data. Follow [SECURITY.md](SECURITY.md) for private disclosure. Contributions use the project's MIT license.
