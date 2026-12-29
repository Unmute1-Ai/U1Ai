# RailBank Core test execution

The GitHub Actions workflow is configured to execute `python -m pytest -q` from this directory. A run is only considered verified when GitHub reports a completed workflow and its job conclusion is `success`. No external settlement is part of this test suite.
