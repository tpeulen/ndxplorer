"""The tests read the shipped settings, never the ones of the person who runs them."""

import pytest


@pytest.fixture(scope="session", autouse=True)
def _a_home_without_settings(tmp_path_factory):
    """An empty home for the run: ``~/.ndxplorer`` holds personal axes, equations and layouts."""
    with pytest.MonkeyPatch.context() as patch:
        home = str(tmp_path_factory.mktemp("home"))
        patch.setenv("HOME", home)
        patch.setenv("USERPROFILE", home)
        patch.delenv("NDXPLORER_SETTINGS_DIR", raising=False)
        yield
